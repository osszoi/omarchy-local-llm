import contextlib
import hashlib
import http.client
import os
import signal
import threading
import time
import urllib.parse

from . import basalt, hf
from .core import CLI, MIB, STATE_DIR, Problem, disk_free, load_config, notify, read_json, unit_active, unit_start, unit_stop, write_json

FOLDER = os.path.join(STATE_DIR, "downloads")
CHUNK = 32 * MIB
THREADS = 8
SPARE = 5 << 30


def key_of(repo, file):
    return hashlib.sha256(f"{repo}/{file}".encode()).hexdigest()[:12]


def record(key):
    if not key.isalnum():
        raise Problem("No such download")
    return os.path.join(FOLDER, f"{key}.json")


def unit(key):
    return f"local-llm-download-{key}"


def all_():
    out = []
    for name in sorted(os.listdir(FOLDER)) if os.path.isdir(FOLDER) else []:
        d = read_json(os.path.join(FOLDER, name)) if name.endswith(".json") else None
        if not d:
            continue
        if d["status"] in ("downloading", "verifying") and not unit_active(unit(d["key"])):
            d["status"] = "paused"
        d["percent"] = int(100 * d["done"] / d["size"]) if d["size"] else 0
        out.append(d)
    return out


def add(repo, file, rev="main"):
    basalt.need()
    _, commit, files = hf.repo_files(repo, rev)
    pack = next((v for v in hf.basalt_versions(files) if v["file"] == file), None)
    if not pack:
        raise Problem("That version is not on Hugging Face any more")
    folder = load_config()["basalt"]["models"]
    for f in pack["files"]:
        if os.path.exists(os.path.join(folder, os.path.basename(f["path"]))):
            raise Problem("There is already a model with that file name on this PC")
    free = disk_free(folder)
    if free < pack["size"] + SPARE:
        raise Problem(f"Not enough disk space: it needs {pack['size'] / 1e9:.0f} GB and there are {free / 1e9:.0f} GB free")
    key = key_of(repo, file)
    if not os.path.exists(record(key)):
        write_json(record(key), {"key": key, "repo": repo, "commit": commit, "file": file, "name": hf.pretty(repo.split("/")[1]),
                                 "variant": pack["label"], "files": pack["files"], "size": pack["size"], "done": 0, "bps": 0,
                                 "status": "downloading", "error": "", "folder": folder})
    resume(key)
    return key


def resume(key):
    if not os.path.exists(record(key)):
        raise Problem("No such download")
    if not unit_active(unit(key)):
        unit_start(unit(key), [CLI, "fetch", key])


def pause(key):
    unit_stop(unit(key))


def cancel(key):
    d = read_json(record(key))
    if not d:
        return
    unit_stop(unit(key))
    for f in d["files"]:
        for end in (".part", ".part.map"):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(target(d, f) + end)
    os.unlink(record(key))


def target(d, f):
    return os.path.join(d["folder"], os.path.basename(f["path"]))


class Source:
    """one file on the hub. the signed address it redirects to expires, and must never see the login"""

    def __init__(self, repo, commit, path, hub=hf.HUB):
        self.first = f"{hub}/{repo}/resolve/{commit}/{urllib.parse.quote(path)}"
        self.hub, self.url, self.lock = urllib.parse.urlsplit(hub).netloc, "", threading.Lock()

    def open(self, url, headers):
        u = urllib.parse.urlsplit(url)
        kind = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
        c = kind(u.netloc, timeout=30)
        c.request("GET", u.path + (f"?{u.query}" if u.query else ""), headers={"User-Agent": "omarchy-local-llm", **headers})
        return c, c.getresponse()

    def address(self, stale=""):
        with self.lock:
            if self.url and self.url != stale:
                return self.url
            url = self.first
            for _ in range(5):
                own = urllib.parse.urlsplit(url).netloc == self.hub
                auth = {"Authorization": f"Bearer {hf.token()}"} if own and hf.token() else {}
                c, r = self.open(url, {"Range": "bytes=0-0", **auth})
                r.read(1)
                c.close()
                if r.status in (301, 302, 303, 307, 308):
                    url = urllib.parse.urljoin(url, r.getheader("Location"))
                    if urllib.parse.urlsplit(url).scheme != urllib.parse.urlsplit(self.first).scheme:
                        raise Problem("Hugging Face sent the download somewhere unsafe")
                    continue
                if r.status in (401, 403):
                    raise Problem("This model needs a Hugging Face login, or you have to accept its terms on its page first")
                if r.status not in (200, 206):
                    raise OSError(f"HTTP {r.status}")
                self.url = url
                return url
            raise OSError("too many redirects")

    def read(self, start, end, stop):
        url = self.address()
        c, r = self.open(url, {"Range": f"bytes={start}-{end - 1}"})
        try:
            if r.status in (401, 403, 410):
                self.address(stale=url)
                raise OSError("address expired")
            if r.status != 206 and not (r.status == 200 and start == 0):
                raise OSError(f"HTTP {r.status}")
            left = end - start
            while left and not stop.is_set():
                block = r.read(min(left, MIB))
                if not block:
                    raise OSError("connection cut")
                left -= len(block)
                yield block
        finally:
            c.close()


def fetch_file(d, f, tick, stop, hub=hf.HUB):
    path = target(d, f)
    part, mapfile = path + ".part", path + ".part.map"
    if os.path.exists(path):
        tick(f["size"])
        return
    count = -(-f["size"] // CHUNK)
    done = set(read_json(mapfile, [])) if os.path.exists(part) else set()
    fd = os.open(part, os.O_RDWR | os.O_CREAT, 0o644)
    os.ftruncate(fd, f["size"])
    tick(sum(min(CHUNK, f["size"] - k * CHUNK) for k in done))
    todo, guard, failure = iter([k for k in range(count) if k not in done]), threading.Lock(), []
    src = Source(d["repo"], d["commit"], f["path"], hub)

    def worker():
        while not stop.is_set() and not failure:
            with guard:
                k = next(todo, None)
            if k is None:
                return
            start, end = k * CHUNK, min(f["size"], (k + 1) * CHUNK)
            for attempt in range(8):
                at = start
                try:
                    for block in src.read(start, end, stop):
                        os.pwrite(fd, block, at)
                        at += len(block)
                        tick(len(block))
                    if stop.is_set():
                        return
                    with guard:
                        done.add(k)
                        write_json(mapfile, sorted(done))
                    break
                except Problem as e:
                    failure.append(e)
                    return
                except (OSError, http.client.HTTPException):
                    tick(start - at)
                    if stop.wait(min(30, 2 ** attempt)):
                        return
            else:
                failure.append(Problem("The connection keeps failing. Press resume to go on from here."))

    threads = [threading.Thread(target=worker, daemon=True) for _ in range(min(THREADS, count))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    os.fsync(fd)
    os.close(fd)
    if failure:
        raise failure[0]


def check_file(d, f, stop):
    path = target(d, f)
    if os.path.exists(path):
        return
    if not f["sha256"]:
        raise Problem("Hugging Face gives no checksum for this file, so it can't be trusted")
    h = hashlib.sha256()
    with open(path + ".part", "rb") as src:
        while block := src.read(8 * MIB):
            h.update(block)
            if stop.is_set():
                return
    if h.hexdigest() != f["sha256"]:
        for end in (".part", ".part.map"):
            os.unlink(path + end)
        raise Problem("The downloaded file is damaged. Start it again.")
    os.rename(path + ".part", path)
    with contextlib.suppress(FileNotFoundError):
        os.unlink(path + ".part.map")


def fetch(key, hub=hf.HUB):
    """runs inside its own unit"""
    d = read_json(record(key))
    if not d:
        raise Problem("No such download")
    stop, guard = threading.Event(), threading.Lock()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    os.makedirs(d["folder"], exist_ok=True)
    d.update(done=0, bps=0, status="downloading", error="")
    seen = []

    def tick(n):
        with guard:
            d["done"] += n

    def report():
        while not finished.wait(1):
            seen.append((time.monotonic(), d["done"]))
            del seen[:-6]
            if len(seen) > 1:
                d["bps"] = max(0, int((seen[-1][1] - seen[0][1]) / (seen[-1][0] - seen[0][0])))
            write_json(record(key), d)

    finished = threading.Event()
    reporter = threading.Thread(target=report, daemon=True)
    reporter.start()
    try:
        for f in d["files"]:
            fetch_file(d, f, tick, stop, hub)
        if not stop.is_set():
            d["status"] = "verifying"
            for f in d["files"]:
                check_file(d, f, stop)
        d["status"] = "paused" if stop.is_set() else "done"
    except Problem as e:
        d.update(status="error", error=str(e))
    except OSError as e:
        d.update(status="error", error=f"Could not write the file: {e.strerror or e}")
    finished.set()
    reporter.join()
    d["bps"] = 0
    if d["status"] == "done":
        basalt.save(target(d, d["files"][0]), {})
        os.unlink(record(key))
        notify("Model downloaded", f"{d['name']} is ready to run")
        return
    write_json(record(key), d)
    if d["status"] == "error":
        notify("Download stopped", f"{d['name']}: {d['error']}", urgency="critical")

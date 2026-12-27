import contextlib
import json
import os
import re
import shutil
import sqlite3
import time

from . import hf
from .core import HOME, MIB, STATE_DIR, UNIT_MAGNITUDE, Problem, http_json, load_config, lock, read_json, run, unit_active, unit_start, unit_stop, write_json

DATA = os.environ.get("MAGNITUDE_HOME") or f"{HOME}/.magnitude"
CACHE = os.path.join(STATE_DIR, "magnitude-models.json")
LOADING = {"preparing": "Preparing", "compiling": "Setting up for this PC", "optimizing": "Tuning for this PC",
           "loading_weights": "Loading"}


def binary():
    found = load_config()["magnitude"]["binary"] or shutil.which("magnitude") or f"{DATA}/bin/magnitude"
    return found if os.access(found, os.X_OK) else ""


def installed():
    return bool(binary())


def need():
    if not installed():
        raise Problem("Magnitude is not installed. See magnitude.dev")


def base():
    return f"http://127.0.0.1:{load_config()['magnitude']['port']}"


def up():
    code, body = http_json(f"{base()}/health", timeout=2)
    return code == 200 and isinstance(body, dict) and (body.get("state") or {}).get("_tag") == "Ready"


def ours():
    return unit_active(UNIT_MAGNITUDE)


def call(*args, timeout=30):
    r = run([binary(), *args, "--json"], timeout=timeout)
    try:
        body = json.loads(r.stdout or r.stderr)
    except ValueError:
        body = None
    if isinstance(body, dict) and body.get("error"):
        raise Problem(hf.shorten(body["error"].get("message") or "Magnitude refused", 300))
    if r.returncode or body is None:
        raise Problem(hf.shorten((r.stderr or r.stdout or "Magnitude did not answer").strip(), 300))
    return body


def ensure_up():
    need()
    if up():
        return
    with lock("magnitude"):
        if not up():
            wake()


def wake():
    file = f"{DATA}/config.json"
    conf = read_json(file, None)
    if conf is not None:
        # only read when the server starts
        conf["modelIdleTimeoutMinutes"] = load_config()["idle_minutes"] or None
        write_json(file, conf)
    if not ours():
        unit_start(UNIT_MAGNITUDE, [binary(), "serve"])
    for _ in range(120):
        time.sleep(0.5)
        if up():
            break
    else:
        raise Problem("Magnitude did not start. Look at the log.")
    save_shared()


def save_shared():
    if not installed() or not up():
        return
    cfg = load_config()
    want = {"vram": cfg["vram_reserve_mib"] * MIB, "ram": cfg["ram_reserve_mib"] * MIB}
    have = call("memory", "show").get("limits") or {}
    args = []
    for pool, size in want.items():
        if (have.get(pool) or {}).get("reserveBytes") != size:
            args += [f"--{pool}-reserve", f"{size // MIB}MiB"]
    if args:
        call("memory", "set", *args)


def speed_of(assessment):
    samples = ((assessment.get("residency") or {}).get("performance") or {}).get("samples") or []
    return round(samples[0].get("estimatedTokensPerSecond") or 0) if samples else 0


def shape(m):
    acq, show = m.get("acquisitionState") or {}, m.get("presentation") or {}
    serving = m.get("servingState") or {}
    verdict = serving.get("assessment") or {}
    origin = m.get("origin") or {}
    where = (origin.get("source") or {}).get("_tag", "")
    size = (acq.get("installation") or {}).get("installedBytes") or m.get("storageBytes") or 0
    fixed = (m.get("contextChoice") or {}).get("tokens")
    context = fixed or (verdict.get("served") or {}).get("contextLength") or 0
    out = {
        "id": m["modelId"], "engine": "magnitude", "name": hf.shorten(show.get("displayName") or m["modelId"], 160),
        "variant": hf.shorten(show.get("variantLabel"), 60), "size": size, "context": context,
        "max_context": (serving.get("metadata") or {}).get("maximumContextLength") or 0,
        "vision": bool((serving.get("capabilities") or {}).get("vision")), "broken": False, "files": [],
        "deletable": origin.get("_tag") == "Added" or where == "Folder", "estimate": speed_of(verdict),
        "caps": {"drafter": bool(m.get("drafter") or m.get("recommendedDrafter") or (m.get("drafterChoice") or {}).get("_tag") == "None")},
        "settings": {"context": fixed or 0, "drafter": (m.get("drafterChoice") or {}).get("_tag") != "None"},
        "state": "stopped",
    }
    if verdict.get("_tag") == "Unsupported":
        out["broken"] = True
    live = acq.get("residencyState") or {}
    if acq.get("_tag") == "Installing":
        p = acq.get("progress") or {}
        done, total = p.get("completedBytes") or 0, p.get("totalBytes") or 0
        out.update(state="downloading", done=done, size=total or size, bps=p.get("bytesPerSecond") or 0,
                   percent=int(100 * done / total) if total else 0)
    elif live.get("_tag") == "Loading":
        out.update(state="loading", percent=int(100 * (live.get("fraction") or 0)), stage=LOADING.get(live.get("stage"), "Loading"))
    elif live.get("_tag") == "Ready":
        out["state"] = "ready"
        out["context"] = (live.get("allocation") or {}).get("contextWindowTokens") or context
    elif live.get("_tag") not in (None, "Unloaded", "Unloading"):
        out.update(state="error", error=hf.shorten(live.get("message") or live.get("_tag"), 300))
    return out


def on_disk(m):
    return (m.get("acquisitionState") or {}).get("_tag") in ("Installed", "External", "Installing", "Optimizing", "Updating")


def models():
    """what magnitude knows; off, the list from last time"""
    if not installed():
        return []
    if not up():
        return [{**m, "state": "stopped"} for m in read_json(CACHE, []) if m.get("state") != "downloading"]
    out = [shape(m) for m in call("models", "list")["models"] if on_disk(m)]
    if [(m["id"], m["context"], m["size"]) for m in read_json(CACHE, [])] != [(m["id"], m["context"], m["size"]) for m in out]:
        write_json(CACHE, out)
    return out


def start(model):
    ensure_up()
    call("models", "load", model)


def stop():
    if installed() and up():
        for m in models():
            if m["state"] in ("ready", "loading"):
                call("models", "stop", m["id"])


def stop_server():
    if ours():
        unit_stop(UNIT_MAGNITUDE)


def save(model, changes):
    ensure_up()
    if "context" in changes:
        call("models", "context", model, str(int(changes["context"])) if changes["context"] else "auto")
    if "drafter" in changes:
        call("models", "drafter", model, "auto" if changes["drafter"] else "none", timeout=60)


def versions(repo):
    ensure_up()
    info = call("models", "show", f"{hf.HUB}/{repo}", timeout=60)["inspection"]
    out = []
    for v in info["versions"]:
        a = v.get("assessment") or {}
        tag = a.get("_tag", "")
        out.append({"file": v["modelId"], "label": hf.shorten(v["label"], 60), "size": v.get("downloadBytes") or v["sizeBytes"],
                    "fit": {"Fits": "fits", "Unsupported": "no"}.get(tag, "big"), "tps": speed_of(a),
                    "context": (a.get("served") or {}).get("contextLength") or 0})
    return sorted(out, key=lambda v: v["size"])


def pull(model):
    ensure_up()
    call("models", "pull", model, timeout=60)


def cancel(model):
    ensure_up()
    call("models", "cancel", model)


def own_files(size):
    """a model found in one of the person's own folders: the files that add up to exactly its size"""
    folders = [p["path"] for loc in call("models", "folders", "list")["locations"] if loc["kind"] == "Folder" for p in loc["paths"]]
    groups, eyes = {}, {}
    for folder in folders:
        for root, _, names in os.walk(folder):
            for path in (os.path.join(root, n) for n in names if n.lower().endswith(".gguf")):
                if "mmproj" in os.path.basename(path).lower():
                    eyes.setdefault(root, set()).add(path)
                else:
                    groups.setdefault(re.sub(r"-\d{5}-of-\d{5}\.gguf$", "", path), set()).add(path)
    hits = []
    for files in groups.values():
        root = os.path.dirname(next(iter(files)))
        alone = sum(os.path.dirname(name) == root for name in groups) == 1
        for extra in (set(), *({eye} for eye in eyes.get(root, ()))):
            if sum(map(os.path.getsize, files | extra)) == size:
                # the part that sees images stays when another model in there may use it
                hits.append(sorted(files | extra if alone else files))
    return hits[0] if size and len(hits) == 1 else []


def delete(model):
    ensure_up()
    m = next((x for x in models() if x["id"] == model), None)
    if not m:
        raise Problem("That model is not on this PC any more")
    if not model.startswith("local:"):
        call("models", "rm", model, timeout=120)
        return m["size"]
    files = own_files(m["size"])
    if not files:
        raise Problem(f"{m['name']} was not deleted: it's in a folder of yours and it's not clear which files are its own. Delete them by hand.")
    freed = sum(map(os.path.getsize, files))
    for file in files:
        os.unlink(file)
    return freed


def last_speed(model):
    """magnitude keeps a log of answers, it has no live figure"""
    with contextlib.suppress(sqlite3.Error):
        with contextlib.closing(sqlite3.connect(f"file:{DATA}/serving-usage.sqlite?mode=ro", uri=True, timeout=1)) as db:
            row = db.execute("select output, generation_ms from usage where model = ? and generation_ms > 0 and output > 8"
                             " order by completed_at desc limit 1", (model,)).fetchone()
            if row:
                return round(row[0] / row[1] * 1000, 1)
    return 0

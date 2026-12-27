import contextlib
import fcntl
import glob
import json
import os
import re
import shutil
import subprocess
import tempfile
import urllib.error
import urllib.request

HOME = os.path.expanduser("~")
CONFIG_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or f"{HOME}/.config", "omarchy-local-llm")
STATE_DIR = os.path.join(os.environ.get("XDG_STATE_HOME") or f"{HOME}/.local/state", "omarchy-local-llm")
CONFIG_FILE = os.path.join(CONFIG_DIR, "config.json")
CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "local-llm")

MIB = 1 << 20
UNIT_BASALT = "local-llm-basalt"
UNIT_MAGNITUDE = "local-llm-magnitude"

DEFAULTS = {
    "basalt": {"dir": "", "binary": "", "config": "", "models": "", "kv": "", "lib": "", "port": 10200},
    "magnitude": {"binary": "", "port": 10100},
    "vram_reserve_mib": 3072,
    "ram_reserve_mib": 6144,
    "idle_minutes": 60,
    "auto_free": False,
    "autostart": False,
    "notify": True,
    "last": None,
    "claude_mcp": [],
}


class Problem(Exception):
    """Something the person can read and act on."""


def merged(base, over):
    out = dict(base)
    for key, value in (over or {}).items():
        out[key] = merged(base[key], value) if isinstance(base.get(key), dict) and isinstance(value, dict) else value
    return out


def read_json(path, fallback=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return fallback


def write_json(path, value):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    mode = os.stat(path).st_mode & 0o777 if os.path.exists(path) else 0o644
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=2)
            f.write("\n")
        os.chmod(tmp, mode)
        os.replace(tmp, os.path.realpath(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def lock(name):
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(os.path.join(STATE_DIR, f"{name}.lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def load_config():
    return merged(DEFAULTS, read_json(CONFIG_FILE, {}))


def save_config(changes):
    with lock("config"):
        cfg = merged(load_config(), changes)
        write_json(CONFIG_FILE, cfg)
    return cfg


def run(argv, timeout=30, env=None):
    try:
        return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        raise Problem(f"{os.path.basename(argv[0])} is not installed")
    except subprocess.TimeoutExpired:
        raise Problem(f"{os.path.basename(argv[0])} did not answer in {timeout} seconds")


def http_json(url, body=None, timeout=3, limit=8 * MIB):
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"} if data else {})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read(limit) or b"null")
    except urllib.error.HTTPError as e:
        try:
            return e.code, json.loads(e.read(limit) or b"null")
        except ValueError:
            return e.code, None
    except (OSError, ValueError):
        return 0, None


# --- systemd: engines and downloads outlive the shell


def unit_active(unit):
    return run(["systemctl", "--user", "is-active", unit]).stdout.strip() in ("active", "activating", "reloading")


def unit_start(unit, argv, env=None):
    run(["systemctl", "--user", "reset-failed", unit])
    cmd = ["systemd-run", "--user", f"--unit={unit}", "--collect", "--quiet", "--expand-environment=no",
           "-p", "TimeoutStopSec=20"]
    cmd += [f"--setenv={k}={v}" for k, v in (env or {}).items()]
    r = run(cmd + ["--"] + argv)
    if r.returncode:
        raise Problem(r.stderr.strip() or f"could not start {unit}")


def unit_stop(unit):
    run(["systemctl", "--user", "stop", unit], timeout=40)


def unit_log(unit, lines=40):
    out = run(["journalctl", "--user", "-u", unit, "-I", "-n", str(lines), "--no-pager", "-o", "cat"]).stdout
    return re.sub(r"\x1b\[[0-9;]*m", "", out).strip()


# --- the machine


def gpu():
    try:
        out = run(["nvidia-smi", "--query-gpu=name,memory.total,memory.used,memory.free",
                   "--format=csv,noheader,nounits"], timeout=5).stdout.splitlines()
        name, total, used, free = [x.strip() for x in out[0].split(",")]
        return {"name": name, "total": int(total), "used": int(used), "free": int(free)}
    except (Problem, IndexError, ValueError):
        return None


def gpu_by_pid():
    try:
        out = run(["nvidia-smi", "--query-compute-apps=pid,used_memory", "--format=csv,noheader,nounits"], timeout=5).stdout
    except Problem:
        return {}
    found = {}
    for line in out.splitlines():
        pid, _, mib = line.partition(",")
        with contextlib.suppress(ValueError):
            found[int(pid)] = found.get(int(pid), 0) + int(mib)
    return found


def ram():
    info = {}
    with open("/proc/meminfo") as f:
        for line in f:
            key, _, rest = line.partition(":")
            info[key] = int(rest.split()[0]) // 1024
    return {"total": info["MemTotal"], "free": info["MemAvailable"], "used": info["MemTotal"] - info["MemAvailable"]}


def engine_use(by_pid):
    """what a loaded model takes: MiB on the card and in ram, by engine"""
    use = {"basalt": [0, 0], "magnitude": [0, 0]}
    for pid, mib in by_pid.items():
        with contextlib.suppress(OSError, StopIteration):
            with open(f"/proc/{pid}/comm") as f:
                comm = f.read()
            name = "basalt" if "basalt" in comm else "magnitude" if "magnitude" in comm else ""
            if not name:
                continue
            with open(f"/proc/{pid}/status") as f:
                rss = next(int(line.split()[1]) for line in f if line.startswith("VmRSS:")) // 1024
            use[name][0] += mib
            use[name][1] += rss
    return use


def disk_free(path):
    while path and not os.path.exists(path):
        path = os.path.dirname(path)
    return shutil.disk_usage(path or "/").free


def first(pattern):
    found = sorted(glob.glob(pattern, recursive=True))
    return found[-1] if found else ""


def harmless(text):
    """names come from strangers, and the notification daemon reads markup and options"""
    return re.sub(r"[<>]", "", str(text)).lstrip("- ")


def notify(headline, text="", glyph="󰧑", urgency="normal", action=None):
    if not load_config()["notify"]:
        return
    cmd = ["omarchy-notification-send", "--app-name", "Local LLM", "-g", glyph, "-u", urgency, harmless(headline), harmless(text)]
    if action:
        cmd += ["--action", *action]
    # the daemon keeps this alive until the toast is gone when there's an action, so don't wait for it
    with contextlib.suppress(OSError):
        subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)

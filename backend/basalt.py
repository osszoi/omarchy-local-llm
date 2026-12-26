import contextlib
import glob
import json
import os
import re
import struct
import subprocess
import tempfile
import time

from . import hf
from .core import (CONFIG_DIR, MIB, STATE_DIR, UNIT_BASALT, Problem, first, http_json, load_config, lock, read_json, run,
                   save_config, unit_active, unit_log, unit_start, unit_stop, write_json)

RESIDENT = 65536
KV_SHOWN = ["nvfp4", "int8", "fp8", "fp16"]
PLANNED = ("kv", "max-context", "kv-resident", "kv-disk", "vram-reserve-mib", "ram-reserve-mib", "spec", "drafter", "ple-io")
STEPS = [1 << 20, 786432, 524288, 262144, 131072, 65536, 32768, 16384, 8192]
# models whose context nobody picked, so it follows what fits on the day
AUTO = os.path.join(STATE_DIR, "auto-context.json")
# the panel's own controls, the rest of an entry shows up under "other options"
OWN = {"model", "alias", "gpu", "max-context", "kv", "kv-resident", "kv-disk", "vision", "reasoning-effort",
       "vram-reserve-mib", "ram-reserve-mib", "idle-unload"}


def detect(folder):
    folder = os.path.abspath(os.path.expanduser(folder))
    found = glob.glob(f"{folder}/bin/basalt") + glob.glob(f"{folder}/*/bin/basalt")
    binary = max(found, key=os.path.getmtime, default="")
    if not binary:
        raise Problem(f"No Basalt program found in {folder}")
    lib = first(f"{folder}/**/libcublas.so.13*")
    return {"dir": folder, "binary": binary, "config": f"{folder}/config.json", "models": f"{folder}/models",
            "kv": f"{folder}/kv", "lib": os.path.dirname(lib) if lib else ""}


def paths():
    p = load_config()["basalt"]
    if p["dir"] and not os.path.exists(p["binary"]):
        # basalt was updated: same folder, new version inside
        with contextlib.suppress(Problem):
            p.update({k: v for k, v in detect(p["dir"]).items() if k in ("binary", "lib")})
    return p


def installed():
    return os.access(paths()["binary"], os.X_OK)


def need():
    if not installed():
        raise Problem("Basalt is not set up. Run: local-llm setup --basalt FOLDER")
    return paths()


def base():
    return f"http://127.0.0.1:{paths()['port']}"


def env():
    lib = paths()["lib"]
    old = os.environ.get("LD_LIBRARY_PATH", "")
    return {"LD_LIBRARY_PATH": lib + (f":{old}" if old else "")} if lib else {}


# --- model files


def parts(path):
    if not path.endswith("-01.basalt"):
        return [path]
    more = sorted(p for p in glob.glob(glob.escape(path[:-len("-01.basalt")]) + "-*.basalt") if hf.SHARD.match(p))
    return more or [path]


def read_meta(path):
    with open(path, "rb") as f:
        head = f.read(65536)
        magic, _, count = struct.unpack_from("<8sII", head, 0)
        if magic != b"BASALTMF":
            raise Problem(f"{os.path.basename(path)} is not a Basalt model")
        names, meta = set(), {}
        for k in range(min(count, 511)):
            name, off, size, _, part, _ = struct.unpack_from("<64sQQ32sB15s", head, 64 + 128 * k)
            name = name.rstrip(b"\0").decode("ascii", "replace")
            names.add(name)
            if name == "meta" and part == 0 and size < 64 * MIB:
                f.seek(off)
                meta = json.loads(f.read(size))
    kv = meta.get("gguf_kv") or {}
    arch = str(kv.get("general.architecture") or "")
    return {"name": hf.shorten(meta.get("name"), 160), "arch": arch, "context": int(kv.get(f"{arch}.context_length") or 0),
            "vision": "vision/mmproj" in names, "moe": bool(kv.get(f"{arch}.expert_count"))}


def meta(path):
    """cached, the header of a 40 GB file is cheap but not every second"""
    st = os.stat(path)
    file, key = os.path.join(STATE_DIR, "headers.json"), f"{path}|{st.st_size}|{int(st.st_mtime)}"
    cache = read_json(file, {})
    if "kv" not in cache.get(key, {}):
        try:
            formats = (plan({"model": path}) or {}).get("kv") or {}
            cache[key] = {**read_meta(path), "kv": formats.get("supported") or [], "kv_default": formats.get("default") or ""}
        except (Problem, OSError, ValueError, struct.error):
            return {"name": "", "arch": "", "context": 0, "vision": False, "moe": False, "kv": [], "kv_default": "", "broken": True}
        write_json(file, {k: v for k, v in cache.items() if os.path.exists(k.split("|")[0])})
    return cache[key]


def caps(info, name):
    ssd = info["arch"] == "qwen4exp" or bool(re.search(r"flash.?next", name, re.I))
    return {"ram": ssd or bool(re.search(r"qwen3\.8.?27b", name, re.I)), "ssd": ssd, "kv": [k for k in KV_SHOWN if k in info["kv"]]}


# --- what fits


def plan(entry):
    """basalt's own dry run, it loads nothing. None when it can't tell"""
    card = entry.get("gpu", 0)
    if not isinstance(card, int):
        return None
    cmd = [paths()["binary"], "--model", entry["model"], "--gpu", str(card), "--gpu-plan"]
    for key in PLANNED:
        if key in entry:
            cmd += [f"--{key}", str(entry[key])]
    try:
        got = json.loads(run(cmd, timeout=20, env={**os.environ, **env()}).stdout)
    except (Problem, ValueError):
        return None
    return got if isinstance(got, dict) else None


def most_context(memory):
    top = ((memory.get("largest_context") or {}).get(memory.get("kv")) or {}).get("starts") or 0
    return next((n for n in STEPS if n <= top), 0)


def default_context(info):
    return min(131072, info["context"] or 131072)


def make_it_fit(entry):
    path = entry["model"]
    picked = path not in read_json(AUTO, [])
    if not picked:
        entry["max-context"] = default_context(meta(path))
    memory = (plan(entry) or {}).get("memory") or {}
    if memory.get("verdict") != "no":
        return
    most = most_context(memory)
    if most and not picked:
        entry["max-context"] = most
        return
    if most:
        raise Problem(f"Not enough graphics memory to remember {entry['max-context'] // 1024}K right now. "
                      f"Up to {most // 1024}K fits, or close games and other programs first.")
    card = (memory.get("cards") or [{}])[0]
    used, reserve = card.get("used") or 0, card.get("reserve") or 0
    short = used + reserve - (card.get("free") or 0)
    if used + reserve > (card.get("total") or 0) > 0:
        raise Problem(f"Too big for this graphics card: it needs {used / 1024 ** 3:.0f} GB and {reserve / 1024 ** 3:.1f} GB are kept free.")
    if short > 0:
        raise Problem(f"Not enough graphics memory right now, about {short / 1024 ** 3:.1f} GB more is needed. "
                      "Close games and other programs, or lower “Keep free for games and apps”.")
    raise Problem(f"Basalt can't start it: {hf.shorten(memory.get('why'), 300)}")


def set_auto(path, on):
    with lock("auto-context"):
        rest = [p for p in read_json(AUTO, []) if p != path]
        write_json(AUTO, rest + [path] if on else rest)


# --- the config file basalt itself reads


def read_config():
    data = read_json(paths()["config"], None)
    if data is None:
        if os.path.exists(paths()["config"]):
            raise Problem(f"{paths()['config']} is not valid JSON")
        data = {}
    data.setdefault("version", 2)
    data.setdefault("models", [])
    data.setdefault("server", {})
    data["server"].setdefault("host", "127.0.0.1")
    data["server"]["port"] = paths()["port"]
    return data


def slug(name, taken):
    out = re.sub(r"[^a-z0-9.]+", "-", name.lower()).strip("-")[:60] or "model"
    n, unique = 2, out
    while unique in taken:
        unique, n = f"{out}-{n}", n + 1
    return unique


def shared(cfg):
    out = {"vram-reserve-mib": cfg["vram_reserve_mib"], "ram-reserve-mib": cfg["ram_reserve_mib"]}
    if cfg["idle_minutes"]:
        out["idle-unload"] = cfg["idle_minutes"] * 60
    return out


def new_entry(path, data):
    info, name = meta(path), os.path.basename(path)
    can = caps(info, name)
    entry = {"model": path, "alias": slug(name.removesuffix(".basalt").removesuffix("-01"), {e.get("alias") for e in data["models"]}),
             "gpu": 0, "max-context": default_context(info), **shared(load_config())}
    if "int8" in can["kv"]:
        entry["kv"] = "int8"
    if info["vision"]:
        entry["vision"] = "dynamic"
    return entry


def entry_for(data, path):
    return next((e for e in data["models"] if e.get("model") == path), None)


def files_on_disk():
    found = [p for p in glob.glob(f"{glob.escape(paths()['models'])}/**/*.basalt", recursive=True)]
    return [p for p in sorted(found) if not (hf.SHARD.match(p) and not p.endswith("-01.basalt"))]


def store_of(entry):
    return "ssd" if entry.get("kv-disk") else "ram" if entry.get("kv-resident") else "gpu"


def models():
    if not installed():
        return []
    data, out = read_config(), []
    listed = [e["model"] for e in data["models"] if isinstance(e.get("model"), str) and os.path.exists(e["model"])]
    for path in listed + [p for p in files_on_disk() if p not in listed]:
        info = meta(path)
        entry = entry_for(data, path) or new_entry(path, data)
        stem = os.path.basename(path).removesuffix(".basalt").removesuffix("-01")
        name, _, quant = (info["name"] or stem).partition(" ")
        if not quant and stem.startswith(name):
            quant = stem[len(name):].strip("-_ ")
        if not quant:
            m = re.search(r"[-_]((?:NV|MX)?FP\d.*|I?Q\d.*|STQ.*)$", name, re.I)
            name, quant = (name[: m.start()], m[1]) if m else (name, "")
        out.append({
            "id": path, "engine": "basalt", "name": hf.pretty(name), "variant": quant, "size": sum(map(os.path.getsize, parts(path))),
            "context": int(entry.get("max-context") or 8192), "max_context": info["context"], "vision": info["vision"],
            "broken": bool(info.get("broken")), "files": parts(path), "deletable": True,
            "caps": caps(info, os.path.basename(path)),
            "settings": {
                "alias": entry.get("alias") or stem, "context": int(entry.get("max-context") or 8192), "store": store_of(entry),
                "kv": entry.get("kv") or info["kv_default"], "effort": entry.get("reasoning-effort", ""),
                "vision": entry.get("vision", "off") != "off",
                "extra": "\n".join(f"{k} = {json.dumps(v)}" for k, v in entry.items() if k not in OWN),
            },
        })
    return out


def parse_extra(text):
    out = {}
    for line in text.splitlines():
        line = line.strip().lstrip("-")
        if not line or line.startswith("#"):
            continue
        key, sep, value = line.partition("=")
        key, value = key.strip(), value.strip()
        if not re.fullmatch(r"[a-z][a-z0-9-]*", key):
            raise Problem(f"“{hf.shorten(line, 40)}” is not an option. Write one per line, like: top-k = 20")
        if key in OWN:
            raise Problem(f"“{key}” already has its own control above")
        try:
            out[key] = json.loads(value) if sep else True
        except ValueError:
            out[key] = value
    return out


def check(data):
    """basalt's own opinion of a config, before it replaces the real one"""
    fd, tmp = tempfile.mkstemp(suffix=".json", dir=os.path.dirname(paths()["config"]))
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f)
        r = run([paths()["binary"], "config", "check", tmp, "--json"], timeout=30, env={**os.environ, **env()})
        try:
            errors = json.loads(r.stdout).get("errors") or []
        except ValueError:
            raise Problem((r.stderr or "Basalt could not check the settings").strip()[-300:])
        if errors:
            raise Problem("Basalt refuses this: " + "; ".join(f"{e.get('path') or 'file'}: {e.get('message')}" for e in errors[:3]))
    finally:
        os.unlink(tmp)


def kv_folder():
    folder = paths()["kv"] or os.path.join(STATE_DIR, "kv")
    if not os.path.isdir(folder):
        os.makedirs(folder)
        with contextlib.suppress(Problem):
            run(["chattr", "+C", folder])
    return folder


def save(path, changes):
    need()
    with lock("basalt"):
        data, automatic = read_config(), False
        entry = entry_for(data, path)
        if entry is None:
            if path not in files_on_disk():
                raise Problem("That model is not on this PC any more")
            entry = new_entry(path, data)
            data["models"].append(entry)
            automatic = True
        can = caps(meta(path), os.path.basename(path))
        if "alias" in changes:
            alias = changes["alias"].strip()
            if not re.fullmatch(r"[\w.:/-]{1,80}", alias):
                raise Problem("The name for other tools can only have letters, numbers, dots and dashes")
            if any(e.get("alias") == alias for e in data["models"] if e is not entry):
                raise Problem("Another model already uses that name")
            entry["alias"] = alias
        if "context" in changes:
            top = meta(path)["context"] or 1 << 20
            entry["max-context"] = max(4096, min(int(changes["context"]), top))
        if "kv" in changes and changes["kv"] in can["kv"]:
            entry["kv"] = changes["kv"]
        if "store" in changes and changes["store"] in ("gpu", "ram", "ssd"):
            store = changes["store"] if changes["store"] == "gpu" or can[changes["store"]] else "gpu"
            entry.pop("kv-disk", None)
            if store == "gpu":
                entry.pop("kv-resident", None)
            else:
                entry["kv-resident"] = max(20480, int(entry.get("kv-resident") or RESIDENT))
            if store == "ssd":
                entry.update({"kv": "int8", "kv-disk": kv_folder()})
        if store_of(entry) == "ssd":
            entry["kv"] = "int8"
        if "vision" in changes:
            if changes["vision"]:
                entry["vision"] = entry.get("vision") if entry.get("vision", "off") != "off" else "dynamic"
            else:
                entry.pop("vision", None)
        if "effort" in changes:
            if changes["effort"]:
                entry["reasoning-effort"] = changes["effort"]
            else:
                entry.pop("reasoning-effort", None)
        if "extra" in changes:
            extra = parse_extra(changes["extra"])
            for key in [k for k in entry if k not in OWN]:
                del entry[key]
            entry.update(extra)
        check(data)
        write_json(paths()["config"], data)
    if automatic or "context" in changes:
        set_auto(path, "context" not in changes)


def save_shared():
    if not installed():
        return
    with lock("basalt"):
        data = read_config()
        for entry in data["models"]:
            entry.pop("idle-unload", None)
            entry.update(shared(load_config()))
        if data["models"]:
            write_json(paths()["config"], data)


# --- running it


def health():
    code, body = http_json(f"{base()}/health", timeout=2)
    return body if code and isinstance(body, dict) and body.get("service") == "basalt" else None


def ours():
    return unit_active(UNIT_BASALT)


def start(path):
    need()
    if not os.path.exists(path):
        raise Problem("That model is not on this PC any more")
    if health() and not ours():
        raise Problem("Basalt is already running outside this panel. Close that one first.")
    with lock("basalt"):
        data = read_config()
        entry = entry_for(data, path)
        if not entry:
            entry = new_entry(path, data)
            set_auto(path, True)
        make_it_fit(entry)
        # the first one is what basalt loads on its own, also for a plain `basalt serve --config`
        data["models"] = [entry] + [e for e in data["models"] if e is not entry and os.path.exists(str(e.get("model")))]
        check(data)
        write_json(paths()["config"], data)
    unit_stop(UNIT_BASALT)
    unit_start(UNIT_BASALT, [paths()["binary"], "serve", "--config", paths()["config"]], env())


def control(what):
    h = health()
    if not h:
        return
    code, body = http_json(f"{base()}/v1/{what}", {"model": h.get("model")}, timeout=30)
    if code == 409:
        raise Problem("The model is answering right now. Try again when it finishes.")
    if code != 200:
        raise Problem(f"Basalt could not do that ({(body or {}).get('error', {}).get('message', code)})")


def stop():
    if ours():
        unit_stop(UNIT_BASALT)
    elif health():
        control("unload")


def alias_of(path):
    entry = entry_for(read_config(), path)
    return entry.get("alias") if entry else None


def live():
    """(health, speed now, speed of the last answer)"""
    h = health()
    if not h:
        return None, 0, 0
    _, st = http_json(f"{base()}/status", timeout=2)
    st = st if isinstance(st, dict) else {}
    h["busy"] = bool(st.get("busy"))
    last = 0
    if h.get("loaded"):
        _, full = http_json(f"{base()}/v1/status", timeout=2)
        full = full if isinstance(full, dict) else {}
        t = full.get("last_timings") or {}
        last = t.get("predicted_per_second") or t.get("tokens_per_s") or 0
        h["uptime"] = full.get("uptime_s") or 0
    return h, float(st.get("tokens_per_s") or 0), float(last or 0)


def refused():
    """basalt stays up when a model doesn't load, only the log tells"""
    said = re.findall(r"error: .* did not load: (.+)", unit_log(UNIT_BASALT))
    return hf.shorten(said[-1], 300) if said else ""


def why_it_failed():
    if refused():
        return refused()
    log = unit_log(UNIT_BASALT)
    bad = [line for line in log.splitlines() if re.search(r"error|fail|refus|cannot|not enough|out of memory", line, re.I)]
    return hf.shorten((bad or log.splitlines() or ["It stopped without saying why"])[-1], 300)


def delete(path):
    need()
    with lock("basalt"):
        data = read_config()
        known = entry_for(data, path) is not None or path in files_on_disk()
        if not known or not path.endswith(".basalt"):
            raise Problem("That model is not on this PC any more")
        freed = 0
        for file in parts(path):
            with contextlib.suppress(FileNotFoundError):
                freed += os.path.getsize(file)
                os.unlink(file)
        data["models"] = [e for e in data["models"] if e.get("model") != path]
        write_json(paths()["config"], data)
    set_auto(path, False)
    return freed

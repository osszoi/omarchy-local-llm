import contextlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request

from . import basalt, download, hf, magnitude
from .core import (CLI, HOME, MIB, STATE_DIR, UNIT_BASALT, UNIT_MAGNITUDE, Problem, disk_free, engine_use, gpu, gpu_by_pid, http_json, load_config, lock,
                   ram, read_json, save_config, unit_log, write_json)

ENGINES = {"basalt": basalt, "magnitude": magnitude}
WANT = os.path.join(STATE_DIR, "running.json")
SPEEDS = os.path.join(STATE_DIR, "speeds.json")
PROMPT = "Explain in simple words how a rainbow forms, then list its colours in order and give one fun fact about each."


def models():
    out = []
    for name, engine in ENGINES.items():
        try:
            out += engine.models()
        except Problem:
            continue
    speeds = read_json(SPEEDS, {})
    for m in out:
        m["tested"] = speeds.get(m["id"], 0)
    return out


def find(text):
    every = models()
    exact = [m for m in every if text in (m["id"], m["settings"].get("alias"))]
    close = exact or [m for m in every if text.lower() in f"{m['name']} {m['variant']}".lower()]
    if len(close) != 1:
        raise Problem("No model like that on this PC" if not close else "More than one matches: " + ", ".join(m["id"] for m in close[:5]))
    return close[0]


def want():
    return read_json(WANT)


def forget():
    with contextlib.suppress(FileNotFoundError):
        os.unlink(WANT)


def run(text):
    m = find(text)
    if m["broken"]:
        raise Problem(f"{m['engine'].title()} can't run this kind of model")
    if m.get("state") == "downloading":
        raise Problem("It is still downloading")
    cfg = load_config()
    with lock("engine"):
        forget()
        stop_all()
        left = ram()["free"] - cfg["ram_reserve_mib"]
        if left < 2048:
            raise Problem(f"Not enough memory to start it: {ram()['free'] / 1024:.0f} GB of RAM are free and "
                          f"{cfg['ram_reserve_mib'] / 1024:.0f} GB are kept for other programs. Close something first.")
        write_json(WANT, {"id": m["id"], "engine": m["engine"], "name": m["name"], "since": time.time(), "ready": False, "starting": True})
        try:
            ENGINES[m["engine"]].start(m["id"])
        except BaseException:
            forget()
            raise
        write_json(WANT, {**want(), "since": time.time(), "starting": False})
        save_config({"last": m["id"]})


def stop_all():
    for engine in ENGINES.values():
        engine.stop()


def stop():
    with lock("engine"):
        forget()
        stop_all()


def free():
    """the card back, but the model stays picked: the next message loads it again"""
    basalt.control("unload")
    magnitude.stop()


def save(text, changes):
    m = find(text)
    ENGINES[m["engine"]].save(m["id"], changes)


def save_shared(changes):
    allowed = {"vram_reserve_mib": (0, 65536), "ram_reserve_mib": (1024, 262144), "idle_minutes": (0, 1440)}
    clean = {}
    for key, value in changes.items():
        if key in allowed:
            low, high = allowed[key]
            clean[key] = max(low, min(high, int(value)))
        elif key in ("auto_free", "autostart", "notify"):
            clean[key] = bool(value)
        elif key == "claude_mcp" and isinstance(value, list):
            clean[key] = [name for name in own_servers() if name in value]
        else:
            raise Problem(f"No setting called {key}")
    save_config(clean)
    if set(clean) & set(allowed):
        basalt.save_shared()
        magnitude.save_shared()


def delete(text):
    m = find(text)
    active = want()
    if active and active["id"] == m["id"]:
        stop()
    freed = ENGINES[m["engine"]].delete(m["id"])
    if load_config()["last"] == m["id"]:
        save_config({"last": None})
    return freed


# --- what other tools need


def connection():
    w = want()
    m = next((x for x in models() if w and x["id"] == w["id"]), None)
    if not m:
        raise Problem("Nothing is running")
    root = basalt.base() if m["engine"] == "basalt" else magnitude.base() + "/inference"
    name = m["settings"]["alias"] if m["engine"] == "basalt" else m["id"]
    return {"openai": f"{root}/v1", "anthropic": root if m["engine"] == "basalt" else f"{root}/anthropic", "model": name,
            "key": "local", "context": m["context"], "images": m["vision"]}


def speed_test():
    c = connection()
    body = {"model": c["model"], "stream": True, "stream_options": {"include_usage": True}, "max_tokens": 300,
            "messages": [{"role": "user", "content": PROMPT}]}
    req = urllib.request.Request(c["openai"] + "/chat/completions", json.dumps(body).encode(), {"Content-Type": "application/json"})
    warm = {"model": c["model"], "max_tokens": 1, "messages": [{"role": "user", "content": "Hi"}]}
    # it may be asleep or still loading, that's not its speed
    http_json(c["openai"] + "/chat/completions", warm, timeout=300)
    began, first_at, count, usage, timing = time.monotonic(), 0, 0, {}, {}
    try:
        with urllib.request.urlopen(req, timeout=300) as r:
            for line in r:
                if not line.startswith(b"data: {"):
                    continue
                chunk = json.loads(line[6:])
                if chunk.get("error"):
                    raise Problem(hf.shorten(chunk["error"].get("message"), 300))
                usage, timing = chunk.get("usage") or usage, chunk.get("timings") or timing
                delta = (chunk.get("choices") or [{}])[0].get("delta") or {}
                if delta.get("content") or delta.get("reasoning_content") or delta.get("reasoning"):
                    count += 1
                    first_at = first_at or time.monotonic()
    except urllib.error.HTTPError as e:
        raise Problem(f"The model refused the test: {hf.shorten(e.read(2000).decode('utf-8', 'replace'), 300)}")
    except (OSError, ValueError):
        raise Problem("The model stopped answering during the test")
    ended = time.monotonic()
    if not first_at:
        raise Problem("The model answered nothing")
    tokens = usage.get("completion_tokens") or count
    speed = timing.get("predicted_per_second") or tokens / max(0.001, ended - first_at)
    speeds = read_json(SPEEDS, {})
    speeds[want()["id"]] = round(speed, 1)
    write_json(SPEEDS, speeds)
    return {"speed": round(speed, 1), "first_word": round(first_at - began, 1), "tokens": tokens}


def own_servers():
    """the mcp servers the person set up in claude code for every folder"""
    known = (read_json(os.path.join(os.environ.get("CLAUDE_CONFIG_DIR") or HOME, ".claude.json"), {}) or {}).get("mcpServers") or {}
    return {name: known[name] for name in sorted(known) if re.fullmatch(r"[\w .:-]{1,64}", name)}


def mcp():
    on = load_config()["claude_mcp"]
    return [{"name": name, "on": name in on} for name in own_servers()]


def picked_servers():
    on = load_config()["claude_mcp"]
    # a file and not an option, they may carry keys and anyone can read a command line
    path = os.path.join(STATE_DIR, "claude-mcp.json")
    if not os.path.exists(path):
        os.makedirs(STATE_DIR, exist_ok=True)
        os.close(os.open(path, os.O_CREAT | os.O_WRONLY, 0o600))
    write_json(path, {"mcpServers": {name: server for name, server in own_servers().items() if name in on}})
    return path


def claude(args):
    c = connection()
    names = ["ANTHROPIC_MODEL"] + [f"ANTHROPIC_DEFAULT_{size}_MODEL" for size in ("OPUS", "SONNET", "HAIKU")]
    env = {**os.environ, "ANTHROPIC_BASE_URL": c["anthropic"], "ANTHROPIC_AUTH_TOKEN": "local",
           **{n: c["model"] for n in names}, "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
           "CLAUDE_CODE_MAX_CONTEXT_TOKENS": str(c["context"]),
           # tools sent later never reach the model
           "ENABLE_TOOL_SEARCH": "false"}
    env.pop("ANTHROPIC_API_KEY", None)
    if not any(a.split("=")[0] == "--effort" for a in args):
        env["CLAUDE_CODE_EFFORT_LEVEL"] = "auto"
    # auto mode asks anthropic's servers if an action is safe, here nobody answers
    manual = ["--permission-mode", "default", "--settings", '{"permissions":{"disableAutoMode":"disable"}}']
    try:
        os.execvpe("claude", ["claude", "--mcp-config", picked_servers(), "--strict-mcp-config", *manual, *args], env)
    except FileNotFoundError:
        raise Problem("Claude Code is not installed")


def open_claude():
    connection()
    subprocess.Popen(["omarchy-launch-terminal", "--", CLI, "claude"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


# --- finding new ones


def search(text, engine="all"):
    link = hf.parse_link(text)
    if link:
        return {"link": True, "repo": link[0], "rev": link[1], "file": link[2], "results": []}
    if len(text.strip()) < 2:
        raise Problem("Write at least two letters")
    return {"link": False, "results": hf.search(text.strip(), engine)}


def versions(text):
    link = hf.parse_link(text)
    if not link:
        raise Problem("That is not a Hugging Face model")
    repo, rev, asked = link
    info, commit, files = hf.repo_files(repo, rev)
    cfg, card, mem = load_config(), gpu() or {"free": 0, "total": 0}, ram()
    mine = [sum(x) for x in zip(*engine_use(gpu_by_pid()).values())]
    now = (card["free"] + mine[0] - cfg["vram_reserve_mib"], mem["free"] + mine[1] - cfg["ram_reserve_mib"])
    most = (card["total"] - cfg["vram_reserve_mib"], mem["total"] - cfg["ram_reserve_mib"])
    out, why = [], ""
    packs = hf.basalt_versions(files)
    if packs and basalt.installed():
        for v in packs:
            out.append({"engine": "basalt", "file": v["file"], "label": v["label"], "size": v["size"], "tps": 0, "context": 0,
                        "fit": hf.fit(v["size"], bool(hf.DENSE.search(f"{repo}/{v['file']}")), now, most)})
    elif packs:
        why = "It is a Basalt model and Basalt is not set up here."
    if any(f["path"].lower().endswith(".gguf") for f in files):
        if magnitude.installed():
            try:
                out += [{"engine": "magnitude", **v} for v in magnitude.versions(repo)]
            except Problem as e:
                why = str(e)
        else:
            why = why or "It is a GGUF model and Magnitude is not installed."
    if not out:
        raise Problem(why or "Neither Basalt nor Magnitude can run this one. Look for a model with “GGUF” or “Basalt” in its name.")
    pick = next((v["file"] for v in out if asked and (v["file"] == asked or v["file"].endswith("/" + asked) or v["label"].lower() == asked.lower())), "")
    return {"repo": repo, "rev": commit, "name": hf.pretty(repo.split("/")[1]), "author": repo.split("/")[0],
            "gated": bool(info.get("gated")), "downloads": int(info.get("downloads") or 0), "likes": int(info.get("likes") or 0),
            "updated": hf.shorten(info.get("lastModified"), 10), "url": f"{hf.HUB}/{repo}", "versions": out,
            "pick": pick or hf.best(out), "asked": bool(pick), "note": why}


def add(repo, file, rev="main"):
    if file.endswith(".basalt"):
        return download.add(repo, file, rev)
    magnitude.need()
    v = next((x for x in magnitude.versions(repo) if x["file"] == file), None)
    if not v:
        raise Problem("That version is not on Hugging Face any more")
    free = disk_free(magnitude.DATA)
    if free < v["size"] + download.SPARE:
        raise Problem(f"Not enough disk space: it needs {v['size'] / 1e9:.0f} GB and there are {free / 1e9:.0f} GB free")
    magnitude.pull(file)
    return file


def download_action(what, key):
    if key.startswith(("hf:", "local:")):
        if what == "resume":
            magnitude.pull(key)
        else:
            magnitude.cancel(key)
    else:
        getattr(download, what)(key)


def log():
    w = want() or {}
    unit = UNIT_MAGNITUDE if w.get("engine") == "magnitude" else UNIT_BASALT
    return unit_log(unit, 200) or "Nothing yet"


def login(token):
    path = os.environ.get("HF_TOKEN_PATH") or f"{HOME}/.cache/huggingface/token"
    req = urllib.request.Request(f"{hf.HUB}/api/whoami-v2", headers={"Authorization": f"Bearer {token}", "User-Agent": "omarchy-local-llm"})
    try:
        with urllib.request.urlopen(req, timeout=15):
            pass
    except urllib.error.HTTPError:
        raise Problem("Hugging Face does not accept that token")
    except OSError:
        raise Problem("Could not reach Hugging Face")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(token)

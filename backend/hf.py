import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request

from .core import HOME, MIB, Problem

HUB = "https://huggingface.co"
REPO = re.compile(r"^[A-Za-z0-9][\w.-]{0,95}/[A-Za-z0-9_][\w.-]{0,95}$")
SHARD = re.compile(r"^(.*)-(\d{2})\.basalt$")
# the ones basalt packs whole on the card, no expert streaming
DENSE = re.compile(r"muse.?glimmer|qwen3\.8-27b|gemma-4-(12|31)b", re.I)


def token():
    for path in (os.environ.get("HF_TOKEN_PATH"), f"{HOME}/.cache/huggingface/token"):
        if path and os.path.isfile(path):
            with open(path) as f:
                return f.read().strip()
    return os.environ.get("HF_TOKEN", "")


def api(path, params=None, timeout=15):
    url = f"{HUB}/api/{path}" + (f"?{urllib.parse.urlencode(params, doseq=True)}" if params else "")
    headers = {"User-Agent": "omarchy-local-llm"}
    if token():
        headers["Authorization"] = f"Bearer {token()}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=timeout) as r:
            return json.loads(r.read(16 * MIB))
    except urllib.error.HTTPError as e:
        if e.code in (401, 403, 404):
            raise Problem("Hugging Face has no public model with that name. It may be private or need a login.")
        if e.code == 429:
            raise Problem("Hugging Face asks to slow down. Try again in a few minutes.")
        raise Problem(f"Hugging Face answered with error {e.code}")
    except (OSError, ValueError):
        raise Problem("Could not reach Hugging Face. Check the internet connection.")


def parse_link(text):
    """(repo, revision, file) from a link, owner/repo or owner/repo:QUANT; None when it's just words"""
    text = text.strip()
    file, rev = "", "main"
    m = re.match(r"^(?:https?://)?(?:www\.)?(?:huggingface\.co|hf\.co)/(.+)$", text, re.I)
    if m:
        parts = [urllib.parse.unquote(p) for p in re.split(r"[?#]", m[1])[0].strip("/").split("/")]
        if parts[0] in ("datasets", "spaces", "collections", "papers", "docs", "blog"):
            raise Problem("That link is not a model.")
        repo = "/".join(parts[:2])
        if len(parts) > 3 and parts[2] in ("tree", "blob", "resolve"):
            rev, file = parts[3], "/".join(parts[4:])
        if not REPO.match(repo):
            raise Problem("That link does not point to a model.")
        return repo, rev, file
    if re.match(r"^https?://", text, re.I):
        raise Problem("Only Hugging Face links work here.")
    text = text.removeprefix("hf:")
    repo, _, quant = text.partition(":")
    return (repo, rev, quant) if REPO.match(repo) else None


def pretty(name):
    name = re.sub(r"\.(basalt|gguf)$", "", name, flags=re.I)
    name = re.sub(r"[-_. ]?(basalt|gguf)$", "", name, flags=re.I)
    return re.sub(r"[-_]+", " ", name).strip() or name


def shorten(text, limit=200):
    return str(text or "")[:limit]


def search(words, engine="all", limit=20):
    def one(tag):
        rows = api("models", {"search": words[:120], "filter": tag, "limit": limit, "sort": "downloads", "direction": -1,
                              "expand[]": ["downloads", "likes", "gated", "lastModified", "tags", "gguf"]})
        return [row for row in rows if isinstance(row, dict) and REPO.match(str(row.get("id", "")))]

    found = {}
    for tag, name in (("basalt", "basalt"), ("gguf", "magnitude")):
        if engine not in ("all", name):
            continue
        for row in one(tag):
            repo = row["id"]
            if repo in found:
                continue
            found[repo] = {
                "repo": repo, "author": repo.split("/")[0], "name": pretty(repo.split("/")[1]), "engine": name,
                "downloads": int(row.get("downloads") or 0), "likes": int(row.get("likes") or 0),
                "gated": bool(row.get("gated")), "updated": shorten(row.get("lastModified"), 10),
                "arch": shorten((row.get("gguf") or {}).get("architecture"), 40),
            }
    return sorted(found.values(), key=lambda r: -r["downloads"])[: limit * 2]


def safe_path(path):
    return bool(path) and not path.startswith("/") and ".." not in path.split("/") and "\0" not in path


def repo_files(repo, rev="main"):
    info = api(f"models/{repo}/revision/{urllib.parse.quote(rev, safe='')}")
    commit = info.get("sha") or rev
    rows = api(f"models/{repo}/tree/{commit}", {"recursive": "true"})
    files = [{"path": r["path"], "size": int(r.get("size") or 0), "sha256": (r.get("lfs") or {}).get("oid", "")}
             for r in rows if r.get("type") == "file" and safe_path(str(r.get("path", "")))]
    return info, commit, files


def basalt_versions(files):
    """one entry per pack, the -01/-02 parts of a split one together"""
    names = {f["path"] for f in files}
    packs = {}
    for f in files:
        if not f["path"].endswith(".basalt"):
            continue
        m = SHARD.match(f["path"])
        split = m and f"{m[1]}-01.basalt" in names
        packs.setdefault(m[1] if split else f["path"], []).append(f)
    common = os.path.commonprefix([os.path.basename(k) for k in packs]) if len(packs) > 1 else ""
    common = common[: max(common.rfind("-"), common.rfind("_")) + 1]
    out = []
    for parts in packs.values():
        parts.sort(key=lambda f: f["path"])
        stem = os.path.basename(parts[0]["path"]).removesuffix(".basalt").removesuffix("-01")
        out.append({"file": parts[0]["path"], "label": stem[len(common):] or stem, "size": sum(f["size"] for f in parts),
                    "files": parts})
    return sorted(out, key=lambda v: v["size"])


def fit(size, dense, now, most):
    """a guess, basalt says nothing before it loads. dense models live on the card, moe ones spill into ram.
    now and most are (vram, ram) MiB: what's free at the moment, and with everything else closed"""
    need = size / MIB
    room, top = (now[0], most[0]) if dense else (sum(now), sum(most) * 1.3)
    return "fits" if need <= room else "tight" if need <= top else "big"


def best(versions):
    """the biggest one that runs well: more bits answer better until the speed drops"""
    good = [v for v in versions if v["fit"] == "fits"]
    quick = [v for v in good if v["tps"] >= 0.7 * max(x["tps"] for x in good)]
    return (quick or versions)[-1 if quick else 0]["file"]

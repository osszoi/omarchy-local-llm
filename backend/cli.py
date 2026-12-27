import argparse
import getpass
import json
import os
import sys

from . import basalt, control, download, hf, magnitude, watch
from .core import CONFIG_FILE, Problem, load_config, notify, save_config


def gb(n):
    return f"{n / 1e9:.1f} GB"


def show_status(s):
    r = s["running"]
    print(f"Running: {r['name']} on {r['engine']} ({r['phase']})" if r else "Nothing is running")
    if s["gpu"]:
        print(f"Graphics memory: {s['gpu']['used'] / 1024:.1f} of {s['gpu']['total'] / 1024:.1f} GB used")
    for m in s["models"]:
        print(f"{'*' if r and r['id'] == m['id'] else ' '} {m['name']} {m['variant']}  [{m['engine']}, {gb(m['size'])}]\n    {m['id']}")
    for d in s["downloads"]:
        print(f"  downloading {d['name']} {d['percent']}% ({d['status']})  {d['key']}")


def show_search(r):
    if r["link"]:
        print(f"{r['repo']}: see its versions with: local-llm versions {r['repo']}")
    for m in r["results"]:
        print(f"{m['repo']}  [{m['engine']}, {m['downloads']} downloads]")


def show_versions(r):
    words = {"fits": "fits", "tight": "tight", "big": "too big", "no": "not supported"}
    for v in r["versions"]:
        print(f"{v['label']:16} {gb(v['size']):>9}  {words[v['fit']]:14} {v['file']}")


def setup(args):
    changes = {}
    folder = args.basalt or os.environ.get("BASALT_DIR", "")
    if folder:
        changes["basalt"] = basalt.detect(folder)
    if args.magnitude:
        changes["magnitude"] = {"binary": os.path.abspath(os.path.expanduser(args.magnitude))}
    cfg = save_config(changes)
    if folder and os.path.exists(cfg["basalt"]["config"]):
        port = (basalt.read_json(cfg["basalt"]["config"], {}).get("server") or {}).get("port")
        if isinstance(port, int) and port:
            save_config({"basalt": {"port": port}})
    return {"config": CONFIG_FILE, "basalt": basalt.installed(), "magnitude": magnitude.installed()}


def show_setup(r):
    print(f"Basalt: {'ready' if r['basalt'] else 'not set up (local-llm setup --basalt FOLDER)'}")
    print(f"Magnitude: {'ready' if r['magnitude'] else 'not found (magnitude.dev)'}")
    print(f"Settings: {r['config']}")


def confirm_delete(args):
    m = control.find(args.model)
    if not args.yes:
        if not sys.stdin.isatty():
            raise Problem("Add --yes to delete without asking")
        print("\n".join(m["files"] or [m["id"]]))
        if input(f"Delete {m['name']} ({gb(m['size'])})? It can only be downloaded again. [y/N] ").strip().lower() != "y":
            raise Problem("Nothing deleted")
    return {"freed": control.delete(m["id"])}


def free(_):
    try:
        control.free()
    except Problem as e:
        notify("The model is still loaded", str(e))
        raise


def parser():
    p = argparse.ArgumentParser(prog="local-llm", description="Run local AI models on Basalt or Magnitude.")
    p.add_argument("--json", action="store_true", help="print JSON")
    sub = p.add_subparsers(dest="command", required=True, metavar="command")

    def command(name, text, fn, *names, show=None):
        c = sub.add_parser(name, help=text)
        for n in names:
            c.add_argument(n)
        c.set_defaults(fn=fn, show=show)
        return c

    command("status", "what is on this PC and what is running", lambda a: watch.Watcher().snapshot(True), show=show_status)
    command("run", "load a model", lambda a: control.run(a.model), "model")
    command("stop", "stop the running model", lambda a: control.stop())
    command("free", "give the graphics memory back until the next message", free)
    c = command("search", "look for models on Hugging Face", lambda a: control.search(" ".join(a.words), a.engine), show=show_search)
    c.add_argument("words", nargs="+")
    c.add_argument("--engine", choices=["all", "basalt", "magnitude"], default="all")
    command("versions", "versions of a Hugging Face model, by link or name", lambda a: control.versions(a.link), "link", show=show_versions)
    c = command("add", "download one version", lambda a: {"key": control.add(a.repo, a.file, a.rev)}, "repo", "file")
    c.add_argument("--rev", default="main")
    c = command("download", "pause, resume or cancel a download", lambda a: control.download_action(a.what, a.key))
    c.add_argument("what", choices=["pause", "resume", "cancel"])
    c.add_argument("key")
    c = command("delete", "delete a model from the disk", confirm_delete, "model")
    c.add_argument("--yes", action="store_true")
    command("save", "change a model's settings, as JSON", lambda a: control.save(a.model, json.loads(a.changes)), "model", "changes")
    command("set", "change the shared settings, as JSON", lambda a: control.save_shared(json.loads(a.changes)), "changes")
    command("connection", "address, model name and key for other tools", lambda a: control.connection(),
            show=lambda r: print("\n".join(f"{k}: {v}" for k, v in r.items())))
    command("test", "measure the running model's speed", lambda a: control.speed_test(),
            show=lambda r: print(f"{r['speed']} tokens/s, first word after {r['first_word']} s"))
    command("claude", "open Claude Code on the running model, with any of its options", lambda a: control.claude(a.extra))
    command("open-claude", "the same, in a new terminal", lambda a: control.open_claude())
    command("mcp", "your MCP servers, and which ones Claude Code gets here", lambda a: control.mcp(),
            show=lambda r: print("\n".join(f"{'on ' if s['on'] else 'off'} {s['name']}" for s in r) or "None set up in Claude Code"))
    command("log", "what the engine said", lambda a: {"text": control.log()}, show=lambda r: print(r["text"]))
    command("login", "save a Hugging Face token", lambda a: control.login(getpass.getpass("Token from huggingface.co/settings/tokens: ").strip()))
    c = command("setup", "find the engines", setup, show=show_setup)
    c.add_argument("--basalt", metavar="FOLDER", help="folder Basalt was unpacked in")
    c.add_argument("--magnitude", metavar="PROGRAM", help="only when it's not in the usual place")
    command("watch", "stream the state, for the panel", lambda a: watch.watch())
    command("fetch", "download in the foreground, used by the background job", lambda a: download.fetch(a.key), "key")
    return p


def main(argv):
    extra = []
    if argv[:1] == ["claude"]:
        argv, extra = argv[:1], argv[1:]
    args = parser().parse_args(argv)
    args.extra = extra
    try:
        result = args.fn(args)
    except Problem as e:
        print(json.dumps({"ok": False, "error": str(e)}) if args.json else str(e), file=sys.stdout if args.json else sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    except ValueError as e:
        print(json.dumps({"ok": False, "error": f"Not valid: {e}"}) if args.json else f"Not valid: {e}")
        return 1
    if args.json:
        print(json.dumps({"ok": True, "data": result}))
    elif result is not None and args.show:
        args.show(result)
    return 0

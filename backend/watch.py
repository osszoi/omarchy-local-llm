import json
import os
import select
import sys
import time

from . import basalt, control, download, hf, magnitude
from .core import (CLI, MIB, STATE_DIR, UNIT_BASALT, Problem, disk_free, engine_use, gpu, gpu_by_pid, load_config, notify, ram, read_json,
                   write_json)

LOW_FOR, LOW_EVERY, SERVER_IDLE = 15, 900, 600


class Watcher:
    def __init__(self):
        self.panel = False
        self.failed = None
        self.low_since = self.low_told = 0
        self.server_idle_since = 0
        self.magnitude_list, self.magnitude_at = [], 0
        self.basalt_list, self.basalt_at = [], 0
        self.pulling = {}
        self.engines = {"basalt": basalt.installed(), "magnitude": magnitude.installed()}

    def lists(self, fresh, busy):
        now = time.monotonic()
        if fresh or not self.basalt_at or (self.panel and now - self.basalt_at > 5):
            self.basalt_list, self.basalt_at = self.ask(basalt), now
        every = 2 if busy else 4 if self.panel else 15
        if fresh or not self.magnitude_at or now - self.magnitude_at > every:
            self.magnitude_list, self.magnitude_at = self.ask(magnitude), now
        return [dict(m) for m in self.basalt_list + self.magnitude_list]

    def ask(self, engine):
        try:
            return engine.models()
        except Problem:
            return self.basalt_list if engine is basalt else self.magnitude_list

    def snapshot(self, fresh=False):
        want = control.want()
        fresh = fresh or bool(want and not want["ready"])
        models = self.lists(fresh, bool(self.pulling))
        speeds = read_json(control.SPEEDS, {})
        for m in models:
            m["tested"] = speeds.get(m["id"], 0)
            m.setdefault("state", "stopped")
        running = self.running(want, models)
        card, mem = gpu() if running or self.panel else None, ram()
        use = engine_use(gpu_by_pid()) if running else {}
        if running:
            running["vram"], running["ram"] = use[running["engine"]]
        downloads = [{"key": d["key"], "engine": "basalt", **{k: d[k] for k in ("name", "variant", "size", "done", "percent", "bps", "status", "error")}}
                     for d in download.all_()]
        pulls = {m["id"]: m for m in models if m["state"] == "downloading"}
        downloads += [{"key": m["id"], "engine": "magnitude", "name": m["name"], "variant": m["variant"], "size": m["size"],
                       "done": m["done"], "percent": m["percent"], "bps": m["bps"], "status": "downloading", "error": ""} for m in pulls.values()]
        self.tell_pulls(pulls, models)
        cfg = load_config()
        self.low_memory(card, running, cfg)
        self.idle_server(want, models)
        return {
            "engines": {name: {"installed": there, "port": cfg[name]["port"]} for name, there in self.engines.items()},
            "models": [m for m in models if m["state"] != "downloading"],
            "running": running, "failed": self.failed, "downloads": downloads, "gpu": card, "ram": mem,
            "disk": disk_free(cfg["basalt"]["models"] or os.path.expanduser("~")), "signed_in": bool(hf.token()),
            "settings": {k: cfg[k] for k in ("vram_reserve_mib", "ram_reserve_mib", "idle_minutes", "auto_free", "autostart", "notify")},
            "cli": CLI,
        }

    def running(self, want, models):
        """the one picked model and how it's doing, also one started by hand outside"""
        health, now, last = basalt.live() if self.engines["basalt"] else (None, 0, 0)
        if not want:
            path = next((m for m in models if health and (health.get("loaded") or health.get("loading"))
                         and m["engine"] == "basalt" and m["settings"]["alias"] == health.get("model")), None)
            path = path or next((m for m in models if m["state"] in ("ready", "loading")), None)
            if not path:
                return None
            want = {"id": path["id"], "engine": path["engine"], "name": path["name"], "since": time.time(), "ready": True}
            write_json(control.WANT, want)
        m = next((x for x in models if x["id"] == want["id"]), None)
        if not m:
            control.forget()
            return None
        out = {"id": m["id"], "engine": m["engine"], "name": m["name"], "variant": m["variant"], "context": m["context"], "vision": m["vision"],
               "phase": "loading", "percent": 0, "stage": "", "busy": False, "speed": 0, "last": 0, "vram": 0, "ram": 0,
               "seconds": int(time.time() - want["since"])}
        if want.get("starting") and time.time() - want["since"] < 180:
            pass
        elif m["engine"] == "basalt":
            self.basalt_state(out, health, now, last, want)
        else:
            self.magnitude_state(out, m, want)
        if out["phase"] == "failed":
            self.failed = {"id": m["id"], "name": m["name"], "error": out["stage"]}
            control.forget()
            notify(f"{m['name']} stopped", out["stage"], urgency="critical")
            return None
        self.failed = None
        m["state"] = out["phase"]
        if out["phase"] == "ready" and not want["ready"]:
            write_json(control.WANT, {**want, "ready": True})
            if not self.panel:
                notify("Model ready", f"{m['name']} is running")
        return out

    def basalt_state(self, out, health, now, last, want):
        if not health:
            if basalt.ours():
                out["phase"] = "loading"
            elif time.time() - want["since"] > 5:
                out.update(phase="failed", stage=basalt.why_it_failed())
            return
        if health.get("loading"):
            out.update(phase="loading", percent=int(health.get("percent") or 0))
        elif health.get("loaded"):
            out.update(phase="ready", busy=health["busy"], speed=round(now, 1), last=round(last, 1))
        elif health.get("error") or health.get("status") == "error":
            out.update(phase="failed", stage=hf.shorten(health.get("error") or "Basalt could not load it", 300))
        elif want["ready"]:
            out["phase"] = "sleeping"
        elif basalt.ours() and basalt.refused():
            out.update(phase="failed", stage=basalt.refused())
            basalt.stop()
        else:
            out["phase"] = "loading"

    def magnitude_state(self, out, m, want):
        if m["state"] in ("ready", "loading"):
            out.update(phase=m["state"], percent=m.get("percent", 0), stage=m.get("stage", ""))
            if m["state"] == "ready":
                out["last"] = magnitude.last_speed(m["id"])
        elif m["state"] == "error":
            out.update(phase="failed", stage=m.get("error") or "Magnitude could not load it")
        elif want["ready"]:
            out["phase"] = "sleeping"
        elif time.time() - want["since"] > 20:
            out.update(phase="failed", stage="Magnitude could not load it")

    def tell_pulls(self, pulls, models):
        for key, name in self.pulling.items():
            if key not in pulls and any(m["id"] == key for m in models):
                notify("Model downloaded", f"{name} is ready to run")
        self.pulling = {k: m["name"] for k, m in pulls.items()}

    def low_memory(self, card, running, cfg):
        if not card or not running or running["phase"] != "ready" or card["free"] > cfg["vram_reserve_mib"] * 0.35:
            self.low_since = 0
            return
        now = time.monotonic()
        self.low_since = self.low_since or now
        if now - self.low_since < LOW_FOR or running["busy"]:
            return
        if cfg["auto_free"]:
            try:
                control.free()
                notify("Graphics memory freed", f"Another program needs it. {running['name']} loads again with your next message.")
            except Problem:
                pass
            self.low_since = 0
        elif not self.low_told or now - self.low_told > LOW_EVERY:
            self.low_told = now
            notify("Graphics memory is almost full", f"{card['free'] / 1024:.1f} GB free. Games and apps may slow down.",
                   action=["Free the GPU", CLI, "free"])

    def idle_server(self, want, models):
        """magnitude's server is ours only when we started it, and it's no use with nothing in it"""
        busy = want or self.pulling or self.panel or any(m["engine"] == "magnitude" and m["state"] != "stopped" for m in models)
        if busy or not self.engines["magnitude"] or not magnitude.up():
            self.server_idle_since = 0
            return
        self.server_idle_since = self.server_idle_since or time.monotonic()
        if time.monotonic() - self.server_idle_since > SERVER_IDLE:
            magnitude.stop_server()
            self.server_idle_since = 0

    def pause(self, shot):
        if self.panel or any(d["status"] in ("downloading", "verifying") for d in shot["downloads"]):
            return 1
        if shot["running"]:
            return 1.5 if shot["running"]["phase"] == "loading" or shot["running"]["busy"] else 3
        return 10


def autostart():
    """once per login, whatever happens to the shell after that"""
    marker = os.path.join(os.environ.get("XDG_RUNTIME_DIR") or STATE_DIR, "omarchy-local-llm-started")
    cfg = load_config()
    if os.path.exists(marker):
        return
    open(marker, "w").close()
    if cfg["autostart"] and cfg["last"] and not control.want():
        try:
            control.run(cfg["last"])
        except Problem as e:
            notify("Could not start the model", str(e), urgency="critical")


def watch():
    os.set_blocking(sys.stdin.fileno(), False)
    autostart()
    w, last, buffer = Watcher(), "", ""
    fresh = True
    while True:
        try:
            shot = w.snapshot(fresh)
        except (Problem, OSError, ValueError, KeyError) as e:
            print(json.dumps({"problem": hf.shorten(e, 300)}), flush=True)
            shot = {"downloads": [], "running": None}
        else:
            text = json.dumps(shot)
            if text != last:
                print(text, flush=True)
                last = text
        fresh, until = False, time.monotonic() + w.pause(shot)
        while not fresh and (left := until - time.monotonic()) > 0:
            if not select.select([sys.stdin], [], [], left)[0]:
                break
            data = sys.stdin.read()
            if data == "":
                return
            buffer += data or ""
            *lines, buffer = buffer.split("\n")
            for line in lines:
                if line in ("open", "close"):
                    w.panel = line == "open"
                if line in ("open", "refresh"):
                    fresh = True
                if line == "dismiss":
                    w.failed, fresh = None, True

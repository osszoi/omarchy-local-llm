import atexit
import hashlib
import http.server
import json
import os
import struct
import sys
import shutil
import tempfile
import threading
import unittest
from unittest import mock

HOME = tempfile.mkdtemp(prefix="local-llm-test-")
atexit.register(shutil.rmtree, HOME)
os.environ.update(HOME=HOME, XDG_CONFIG_HOME=f"{HOME}/config", XDG_STATE_HOME=f"{HOME}/state", XDG_RUNTIME_DIR=f"{HOME}/run", HF_TOKEN="secret")
os.environ.pop("HF_TOKEN_PATH", None)
sys.dont_write_bytecode = True
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))

from backend import basalt, cli, control, core, download, hf, magnitude, watch  # noqa: E402

core.notify = download.notify = watch.notify = lambda *a, **k: TOLD.append(a)
TOLD = []


def pack(path, arch="qwen4exp", context=1048576, vision=True, moe=256, name="Some-Model Q4"):
    meta = json.dumps({"name": name, "gguf_kv": {"general.architecture": arch, f"{arch}.context_length": context,
                                                 f"{arch}.expert_count": moe}}).encode()
    names = [("meta", 65536, len(meta))] + ([("vision/mmproj", 65536, 0)] if vision else [])
    head = struct.pack("<8sII", b"BASALTMF", 2, len(names)).ljust(64, b"\0")
    for n, off, size in names:
        head += struct.pack("<64sQQ32sB15s", n.encode(), off, size, b"", 0, b"")
    with open(path, "wb") as f:
        f.write(head.ljust(65536, b"\0") + meta)


class Links(unittest.TestCase):
    def test_links(self):
        for text, want in {
            "https://huggingface.co/a/b": ("a/b", "main", ""),
            "huggingface.co/a/b/tree/main": ("a/b", "main", ""),
            "https://hf.co/a/b/blob/v2/dir/x%20y.gguf?download=true": ("a/b", "v2", "dir/x y.gguf"),
            "a/b:Q4_K_M": ("a/b", "main", "Q4_K_M"),
            "hf:a/b": ("a/b", "main", ""),
        }.items():
            self.assertEqual(hf.parse_link(text), want, text)

    def test_words_are_not_links(self):
        for text in ("qwen uncensored", "gemma", "a/b/c", "../etc/passwd", "a/../b"):
            self.assertIsNone(hf.parse_link(text), text)

    def test_other_sites_are_refused(self):
        for text in ("https://evil.example/a/b", "https://huggingface.co.evil.example/a/b", "https://huggingface.co/datasets/a/b",
                     "https://huggingface.co/a/%2e%2e"):
            with self.assertRaises(core.Problem, msg=text):
                hf.parse_link(text)

    def test_paths_cannot_escape(self):
        for path in ("/etc/x", "../x", "a/../../x", "", "a\0b"):
            self.assertFalse(hf.safe_path(path), path)


class Versions(unittest.TestCase):
    def test_parts_go_together(self):
        files = [{"path": p, "size": s, "sha256": ""} for p, s in
                 (("M-FP4-01.basalt", 5), ("M-FP4-02.basalt", 6), ("M-Q8.basalt", 7), ("M-Q9-02.basalt", 1), ("readme.md", 9))]
        got = {v["label"]: (v["size"], v["file"]) for v in hf.basalt_versions(files)}
        self.assertEqual(got, {"FP4": (11, "M-FP4-01.basalt"), "Q8": (7, "M-Q8.basalt"), "Q9-02": (1, "M-Q9-02.basalt")})

    def test_fit(self):
        gib = 1 << 30
        self.assertEqual(hf.fit(8 * gib, True, (9000, 50000), (13000, 58000)), "fits")
        self.assertEqual(hf.fit(12 * gib, True, (9000, 50000), (13000, 58000)), "tight")
        self.assertEqual(hf.fit(26 * gib, True, (9000, 50000), (13000, 58000)), "big")
        self.assertEqual(hf.fit(36 * gib, False, (9000, 50000), (13000, 58000)), "fits")
        self.assertEqual(hf.fit(200 * gib, False, (9000, 50000), (13000, 58000)), "big")

    def test_best(self):
        def v(file, tps, fit="fits"):
            return {"file": file, "tps": tps, "fit": fit}
        self.assertEqual(hf.best([v("q2", 60), v("q4", 50), v("q8", 20)]), "q4")
        self.assertEqual(hf.best([v("a", 0), v("b", 0), v("c", 0, "big")]), "b")
        self.assertEqual(hf.best([v("a", 0, "big"), v("b", 0, "big")]), "a")


class Hub(http.server.BaseHTTPRequestHandler):
    data, hits, tokens, cut = b"", [], [], 0

    def log_message(self, *_):
        pass

    def do_GET(self):
        if self.path.startswith("/o/m/resolve"):
            Hub.tokens.append(("hub", self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{self.server.other}/cdn?sig=1")
            self.end_headers()
            return
        Hub.tokens.append(("cdn", self.headers.get("Authorization")))
        a, b = (int(x) for x in self.headers["Range"].split("=")[1].split("-"))
        Hub.hits.append((a, b))
        body = Hub.data[a:b + 1]
        self.send_response(206)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if Hub.cut and len(body) > 10:
            Hub.cut -= 1
            body = body[: len(body) // 2]
        self.wfile.write(body)


class Downloads(unittest.TestCase):
    def setUp(self):
        self.hub, self.cdn = (http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hub) for _ in range(2))
        self.hub.other = self.cdn.other = self.cdn.server_port
        for s in (self.hub, self.cdn):
            threading.Thread(target=s.serve_forever, daemon=True).start()
        Hub.data = os.urandom(5 * 1024 * 1024 + 77)
        Hub.hits, Hub.tokens, Hub.cut = [], [], 0
        self.url = f"http://127.0.0.1:{self.hub.server_port}"
        self.dir = tempfile.mkdtemp(dir=HOME)
        self.patches = [mock.patch.object(download, "CHUNK", 1 << 20), mock.patch.object(download.basalt, "save", lambda *a: None)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        for s in (self.hub, self.cdn):
            s.shutdown()
            s.server_close()

    def job(self, sha=None):
        d = {"key": "abc123", "repo": "o/m", "commit": "c", "file": "m.basalt", "name": "m", "variant": "", "size": len(Hub.data), "done": 0,
             "bps": 0, "status": "downloading", "error": "", "folder": self.dir,
             "files": [{"path": "sub/m.basalt", "size": len(Hub.data), "sha256": sha or hashlib.sha256(Hub.data).hexdigest()}]}
        core.write_json(download.record("abc123"), d)
        return d

    def read(self):
        with open(f"{self.dir}/m.basalt", "rb") as f:
            return f.read()

    def test_whole(self):
        self.job()
        download.fetch("abc123", self.url)
        self.assertEqual(self.read(), Hub.data)
        self.assertEqual(os.listdir(self.dir), ["m.basalt"])
        self.assertFalse(os.path.exists(download.record("abc123")))

    def test_token_stays_with_the_hub(self):
        self.job()
        download.fetch("abc123", self.url)
        self.assertEqual({t for who, t in Hub.tokens if who == "hub"}, {"Bearer secret"})
        self.assertEqual({t for who, t in Hub.tokens if who == "cdn"}, {None})

    def test_cut_connections_are_retried(self):
        self.job()
        Hub.cut = 3
        download.fetch("abc123", self.url)
        self.assertEqual(self.read(), Hub.data)

    def test_resume_asks_only_for_the_rest(self):
        d = self.job()
        with open(f"{self.dir}/m.basalt.part", "wb") as f:
            f.write(Hub.data[: 3 << 20].ljust(len(Hub.data), b"\0"))
        core.write_json(f"{self.dir}/m.basalt.part.map", [0, 1, 2])
        download.fetch(d["key"], self.url)
        self.assertEqual(self.read(), Hub.data)
        self.assertTrue(all(a >= 3 << 20 for a, b in Hub.hits if b))

    def test_damaged_file_is_thrown_away(self):
        self.job(sha="0" * 64)
        download.fetch("abc123", self.url)
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(core.read_json(download.record("abc123"))["status"], "error")

    def test_odd_keys_are_refused(self):
        with self.assertRaises(core.Problem):
            download.record("../../x")


class Settings(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(dir=HOME)
        os.makedirs(f"{self.dir}/bin")
        os.makedirs(f"{self.dir}/models")
        with open(f"{self.dir}/bin/basalt", "w") as f:
            f.write('#!/bin/sh\ncase "$*" in *--gpu-plan*) exec cat "$(dirname "$0")/plan.json";; esac\ngrep -q bad-option "$3" && echo \'{"errors":[{"path":"models[0]","message":"unknown"}]}\' || echo \'{"errors":[]}\'\n')
        os.chmod(f"{self.dir}/bin/basalt", 0o755)
        self.planned()
        self.qwen, self.muse = f"{self.dir}/models/Q.basalt", f"{self.dir}/models/Muse-Glimmer-FP4-01.basalt"
        pack(self.qwen)
        pack(self.muse, arch="museglimmer", context=65536, vision=False, moe=0)
        pack(self.muse.replace("-01", "-02"))
        core.write_json(core.CONFIG_FILE, {"basalt": basalt.detect(self.dir)})

    def planned(self, verdict="fits", starts=0, used=11, free=14, total=16):
        gib = 1024 ** 3
        core.write_json(f"{self.dir}/bin/plan.json", {"kv": {"supported": ["fp16", "int8", "nvfp4", "k8v5"], "default": "fp16"}, "memory": {
            "kv": "int8", "verdict": verdict, "why": "no room", "largest_context": {"int8": {"starts": starts}},
            "cards": [{"used": used * gib, "reserve": 3 * gib, "free": free * gib, "total": total * gib}]}})

    def start(self, path):
        with mock.patch.multiple(basalt, health=lambda: None, unit_start=mock.DEFAULT, unit_stop=mock.DEFAULT) as did:
            basalt.start(path)
        did["unit_start"].assert_called_once()

    def test_formats_come_from_basalt(self):
        self.assertEqual(basalt.models()[0]["caps"]["kv"], ["nvfp4", "int8", "fp16"])

    def test_a_new_model_remembers_what_fits(self):
        basalt.save(self.qwen, {})
        self.planned("no", starts=46080)
        self.start(self.qwen)
        self.assertEqual(self.entry(self.qwen)["max-context"], 32768)
        self.planned("ram")
        self.start(self.qwen)
        self.assertEqual(self.entry(self.qwen)["max-context"], 131072)

    def test_a_picked_context_is_never_changed(self):
        basalt.save(self.qwen, {"context": 524288})
        self.planned("no", starts=300000)
        with self.assertRaisesRegex(core.Problem, "remember 512K right now. Up to 256K fits"):
            self.start(self.qwen)
        self.assertEqual(self.entry(self.qwen)["max-context"], 524288)

    def test_no_room_is_said_in_plain_words(self):
        self.planned("no", used=11, free=10)
        with self.assertRaisesRegex(core.Problem, "about 4.0 GB more"):
            self.start(self.muse)
        self.planned("no", used=15, free=10)
        with self.assertRaisesRegex(core.Problem, "Too big for this graphics card"):
            self.start(self.muse)

    def test_starts_without_a_plan(self):
        os.unlink(f"{self.dir}/bin/plan.json")
        self.start(self.muse)
        self.assertEqual(self.entry(self.muse)["max-context"], 65536)

    def entry(self, path):
        return basalt.entry_for(basalt.read_config(), path)

    def test_found_on_disk(self):
        got = {m["id"]: m for m in basalt.models()}
        self.assertEqual(set(got), {self.qwen, self.muse})
        self.assertEqual(len(got[self.muse]["files"]), 2)
        self.assertEqual((got[self.muse]["vision"], got[self.muse]["max_context"], got[self.muse]["caps"]["ssd"]), (False, 65536, False))
        self.assertTrue(got[self.qwen]["vision"])

    def test_ssd(self):
        basalt.save(self.qwen, {"store": "ssd", "kv": "nvfp4", "context": 524288})
        e = self.entry(self.qwen)
        self.assertEqual((e["kv"], e["kv-resident"], e["max-context"]), ("int8", 65536, 524288))
        self.assertTrue(os.path.isdir(e["kv-disk"]))
        basalt.save(self.qwen, {"store": "gpu"})
        self.assertFalse({"kv-disk", "kv-resident"} & set(self.entry(self.qwen)))

    def test_ssd_is_not_offered_where_it_does_not_work(self):
        basalt.save(self.muse, {"store": "ssd", "context": 999999})
        self.assertNotIn("kv-disk", self.entry(self.muse))
        self.assertEqual(self.entry(self.muse)["max-context"], 65536)

    def test_bad_settings_are_not_saved(self):
        basalt.save(self.qwen, {"context": 32768})
        with self.assertRaises(core.Problem):
            basalt.save(self.qwen, {"extra": "bad-option = 1", "context": 65536})
        self.assertEqual(self.entry(self.qwen)["max-context"], 32768)
        self.assertEqual([f for f in os.listdir(self.dir) if f.startswith("tmp")], [])

    def test_extra(self):
        basalt.save(self.qwen, {"extra": "top-k = 20\n--debug\n# no\nreasoning-wrap-up = bare"})
        e = self.entry(self.qwen)
        self.assertEqual((e["top-k"], e["debug"], e["reasoning-wrap-up"]), (20, True, "bare"))
        basalt.save(self.qwen, {"extra": ""})
        self.assertNotIn("top-k", self.entry(self.qwen))
        for text in ("max-context = 1", "rm -rf /"):
            with self.assertRaises(core.Problem):
                basalt.save(self.qwen, {"extra": text})

    def test_unknown_options_survive_other_changes(self):
        data = basalt.read_config()
        data["models"] = [{"model": self.qwen, "alias": "mine", "max-context": 8192, "draft": "auto"}]
        core.write_json(basalt.paths()["config"], data)
        basalt.save(self.qwen, {"context": 16384})
        self.assertEqual((self.entry(self.qwen)["draft"], self.entry(self.qwen)["alias"]), ("auto", "mine"))

    def test_reserve_reaches_every_model(self):
        for p in (self.qwen, self.muse):
            basalt.save(p, {})
        with mock.patch.object(magnitude, "save_shared"):
            control.save_shared({"vram_reserve_mib": 1536, "idle_minutes": 0})
        self.assertEqual({e["vram-reserve-mib"] for e in basalt.read_config()["models"]}, {1536})
        self.assertFalse(any("idle-unload" in e for e in basalt.read_config()["models"]))

    def test_unknown_shared_setting(self):
        with self.assertRaises(core.Problem):
            control.save_shared({"cli": "x"})

    def test_delete_takes_every_part_and_nothing_else(self):
        basalt.save(self.muse, {})
        basalt.delete(self.muse)
        self.assertEqual(os.listdir(f"{self.dir}/models"), ["Q.basalt"])
        self.assertIsNone(self.entry(self.muse))
        outside = f"{self.dir}/keep.basalt"
        pack(outside)
        with self.assertRaises(core.Problem):
            basalt.delete(outside)
        self.assertTrue(os.path.exists(outside))

    def test_not_a_model(self):
        with open(f"{self.dir}/models/junk.basalt", "wb") as f:
            f.write(b"<html>" * 100)
        self.assertTrue(next(m for m in basalt.models() if "junk" in m["id"])["broken"])


class OwnFolder(unittest.TestCase):
    """magnitude tells only the size of a model it found in a folder"""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        for name, size in {"Big-00001-of-00002.gguf": 500, "Big-00002-of-00002.gguf": 300, "mmproj-Big.gguf": 70, "small/Small.gguf": 90}.items():
            os.makedirs(os.path.dirname(f"{self.dir}/{name}"), exist_ok=True)
            with open(f"{self.dir}/{name}", "wb") as f:
                f.write(b"x" * size)

    def delete(self, size):
        folders = {"locations": [{"kind": "Folder", "paths": [{"path": self.dir}]}, {"kind": "Folder", "paths": [{"path": f"{self.dir}/small"}]}]}
        with mock.patch.object(magnitude, "ensure_up"), mock.patch.object(magnitude, "call", return_value=folders), \
                mock.patch.object(magnitude, "models", return_value=[{"id": "local:x", "name": "X", "size": size}]):
            return magnitude.delete("local:x")

    def left(self):
        return sorted(name for _, _, names in os.walk(self.dir) for name in names)

    def test_the_part_that_sees_images_goes_too(self):
        self.assertEqual(self.delete(870), 870)
        self.assertEqual(self.left(), ["Small.gguf"])

    def test_it_stays_when_another_model_may_use_it(self):
        with open(f"{self.dir}/Other.gguf", "wb") as f:
            f.write(b"x" * 10)
        self.assertEqual(self.delete(870), 800)
        self.assertEqual(self.left(), ["Other.gguf", "Small.gguf", "mmproj-Big.gguf"])

    def test_without_it(self):
        self.assertEqual(self.delete(90), 90)
        self.assertEqual(self.left(), ["Big-00001-of-00002.gguf", "Big-00002-of-00002.gguf", "mmproj-Big.gguf"])

    def test_nothing_goes_when_unsure(self):
        with open(f"{self.dir}/small/Twin.gguf", "wb") as f:
            f.write(b"x" * 90)
        for size in (90, 12345, 0):
            with self.assertRaises(core.Problem):
                self.delete(size)
        self.assertEqual(len(self.left()), 5)


class Commands(unittest.TestCase):
    def test_claude_gets_its_own_options(self):
        with mock.patch.object(control, "claude", return_value=None) as opened:
            cli.main(["claude", "-p", "say hi", "--model", "x"])
        opened.assert_called_once_with(["-p", "say hi", "--model", "x"])

    def opened(self, *args, picked=()):
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home)
        with open(f"{home}/.claude.json", "w") as f:
            json.dump({"mcpServers": {"desktop": {"command": "x", "env": {"KEY": "secret"}}, "other": {"url": "https://x.invalid"}, "<b>": {}}}, f)
        where = {"openai": "http://x/v1", "anthropic": "http://x", "model": "m", "key": "local", "context": 4096, "images": False}
        with mock.patch.dict(os.environ, {"CLAUDE_CONFIG_DIR": home}), mock.patch.object(control, "STATE_DIR", home), \
                mock.patch.object(control, "connection", return_value=where), mock.patch.object(control, "load_config", return_value={"claude_mcp": list(picked)}), \
                mock.patch.object(control.os, "execvpe") as run:
            names = [s["name"] for s in control.mcp()]
            control.claude(list(args))
        _, argv, env = run.call_args[0]
        path = argv[argv.index("--mcp-config") + 1]
        with open(path) as f:
            return argv, env, list(json.load(f)["mcpServers"]), names, os.stat(path).st_mode & 0o777

    def test_claude_on_a_local_model(self):
        argv, env, servers, names, mode = self.opened("-p", "hi", picked=["desktop", "gone"])
        self.assertEqual((names, servers, mode), (["desktop", "other"], ["desktop"], 0o600))
        self.assertNotIn("secret", " ".join(argv))
        self.assertEqual(argv[-2:], ["-p", "hi"])
        self.assertIn("disableAutoMode", " ".join(argv))
        self.assertEqual((env["CLAUDE_CODE_EFFORT_LEVEL"], env["ENABLE_TOOL_SEARCH"]), ("auto", "false"))

    def test_no_tools_until_picked_and_effort_can_be_given(self):
        with mock.patch.dict(os.environ):
            os.environ.pop("CLAUDE_CODE_EFFORT_LEVEL", None)
            _, env, servers, _, _ = self.opened("--effort", "low")
        self.assertEqual(servers, [])
        self.assertNotIn("CLAUDE_CODE_EFFORT_LEVEL", env)


class Notifications(unittest.TestCase):
    def test_names_from_strangers(self):
        self.assertEqual(core.harmless('<img src="https://x.invalid/t">Qwen'), 'img src="https://x.invalid/t"Qwen')
        self.assertEqual(core.harmless("--exec reboot"), "exec reboot")


class Watching(unittest.TestCase):
    def setUp(self):
        TOLD.clear()
        with mock.patch.object(basalt, "installed", return_value=True), mock.patch.object(magnitude, "installed", return_value=False):
            self.w = watch.Watcher()
        self.running = {"phase": "ready", "busy": False, "name": "M"}

    def low(self, seconds, free=500, **cfg):
        with mock.patch.object(watch.time, "monotonic", return_value=1000 + seconds):
            self.w.low_memory({"free": free}, self.running, {"vram_reserve_mib": 3072, "auto_free": False, **cfg})

    def test_low_memory_waits_and_tells_once(self):
        self.low(0)
        self.low(10)
        self.assertEqual(TOLD, [])
        self.low(16)
        self.low(60)
        self.assertEqual(len(TOLD), 1)
        self.low(1000)
        self.assertEqual(len(TOLD), 2)

    def test_low_memory_forgets_when_it_passes(self):
        self.low(0)
        self.low(10, free=4000)
        self.low(16)
        self.assertEqual(TOLD, [])

    def test_auto_free_never_cuts_an_answer(self):
        with mock.patch.object(control, "free") as free:
            self.running["busy"] = True
            self.low(0, auto_free=True)
            self.low(20, auto_free=True)
            free.assert_not_called()
            self.running["busy"] = False
            self.low(21, auto_free=True)
            free.assert_called_once()

    def test_crash_is_told_with_the_reason(self):
        m = {"id": "x", "engine": "basalt", "name": "M", "variant": "", "context": 1, "vision": False, "state": "stopped", "settings": {"alias": "a"}}
        with mock.patch.object(basalt, "live", return_value=(None, 0, 0)), mock.patch.object(basalt, "ours", return_value=False), \
                mock.patch.object(basalt, "why_it_failed", return_value="no memory"):
            self.assertIsNone(self.w.running({"id": "x", "engine": "basalt", "name": "M", "since": 0, "ready": True}, [m]))
        self.assertEqual(self.w.failed["error"], "no memory")
        self.assertEqual(TOLD[0][1], "no memory")

    def test_a_slow_start_is_not_a_crash(self):
        m = {"id": "x", "engine": "magnitude", "name": "M", "variant": "", "context": 1, "vision": False, "state": "stopped", "settings": {}}
        with mock.patch.object(basalt, "live", return_value=(None, 0, 0)):
            now = watch.time.time()
            got = self.w.running({"id": "x", "engine": "magnitude", "name": "M", "since": now - 60, "ready": False, "starting": True}, [m])
            self.assertEqual(got["phase"], "loading")
            m["state"] = "stopped"
            self.assertIsNone(self.w.running({"id": "x", "engine": "magnitude", "name": "M", "since": now - 60, "ready": False}, [m]))

    def test_a_refused_load_is_told(self):
        out, log = {"phase": "loading"}, "[server] error: qwen did not load: no room"
        with mock.patch.multiple(basalt, ours=lambda: True, unit_log=lambda unit: log, stop=mock.DEFAULT) as did:
            self.w.basalt_state(out, {"loaded": False, "busy": False}, 0, 0, {"ready": False, "since": 0})
        self.assertEqual(out, {"phase": "failed", "stage": "no room"})
        did["stop"].assert_called_once()

    def test_unloaded_on_its_own_is_asleep_not_crashed(self):
        out = {"phase": "loading"}
        self.w.basalt_state(out, {"loaded": False, "busy": False}, 0, 0, {"ready": True, "since": 0})
        self.assertEqual(out["phase"], "sleeping")


if __name__ == "__main__":
    unittest.main()

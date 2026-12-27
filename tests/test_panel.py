import json
import os
import re
import shutil
import subprocess
import tempfile
import unittest

HERE = os.path.dirname(os.path.realpath(__file__))
ROOT = os.path.dirname(HERE)
SHELL = os.path.join(os.environ.get("OMARCHY_PATH", "/usr/share/omarchy"), "shell")
KEEP = os.environ.get("SCENE_KEEP", "")


@unittest.skipUnless(shutil.which("quickshell") and os.path.isdir(SHELL), "needs quickshell and the Omarchy shell")
class PanelTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="local-llm-scene-")
        cls.out = KEEP or os.path.join(cls.dir, "out")
        conf = os.path.join(cls.dir, "conf")
        os.makedirs(os.path.join(conf, "Ui"))
        os.makedirs(cls.out, exist_ok=True)
        for name in os.listdir(os.path.join(SHELL, "Ui")):
            src = os.path.join(HERE, "qml", name) if name == "KeyboardPanel.qml" else os.path.join(SHELL, "Ui", name)
            os.symlink(src, os.path.join(conf, "Ui", name))
        os.symlink(os.path.join(SHELL, "Commons"), os.path.join(conf, "Commons"))
        for name in ("views", "lib", "i18n", "Panel.qml"):
            os.symlink(os.path.join(ROOT, name), os.path.join(conf, name))
        os.symlink(os.path.join(HERE, "qml", "Scene.qml"), os.path.join(conf, "shell.qml"))
        env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software", "QT_QPA_PLATFORMTHEME": "", "QT_STYLE_OVERRIDE": "",
               "SCENE_OUT": cls.out, "SCENE_DATA": os.environ.get("SCENE_DATA") or os.path.join(HERE, "scene.json"), "OMARCHY_PATH": os.path.dirname(SHELL)}
        r = subprocess.run(["quickshell", "-p", os.path.join(conf, "shell.qml"), "--no-color"], env=env, capture_output=True, text=True, timeout=50)
        cls.log = r.stdout + r.stderr
        found = re.search(r"CALLS (.*)", cls.log)
        cls.calls = json.loads(found[1]) if found else []
        found = re.search(r"NAMES (.*)", cls.log)
        cls.names = json.loads(found[1]) if found else []

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir)

    def test_no_qml_errors(self):
        bad = [line for line in self.log.splitlines() if re.search(r"BROKEN|(WARN|ERROR).*(\.qml|\.js)", line)]
        self.assertEqual(bad, [], self.log[-3000:])

    def test_every_page_was_drawn(self):
        self.assertEqual(len([f for f in os.listdir(self.out) if f.endswith(".png")]), 18, self.log[-3000:])

    def test_save_sends_only_what_changed_then_reloads(self):
        model = "/home/me/basalt/models/Qwen4-35B-A3B-NVFP4-IQ4_NL.basalt"
        at = self.calls.index(["save", model, '{"store":"ram"}'])
        self.assertEqual(self.calls[at + 1: at + 3], [["set", '{"vram_reserve_mib":1536}'], ["run", model]])

    def test_opening_and_picking_changes_nothing(self):
        done = [c[0] for c in self.calls]
        self.assertEqual((done.count("save"), done.count("set"), done.count("run"), done.count("delete")), (1, 4, 1, 2))

    def test_picking_tools_for_claude(self):
        sent = [json.loads(c[1])["claude_mcp"] for c in self.calls if c[0] == "set" and "claude_mcp" in c[1]]
        self.assertEqual(sent, [["browser", "desktop"], ["browser"], ["browser", "desktop"]])

    def test_two_deletes_in_a_row_both_run(self):
        self.assertEqual(len({n for n in self.names if n.startswith("delete ")}), 2, self.names)

    def test_search_words_cannot_become_options(self):
        self.assertIn(["search", "--engine", "all", "--", "qwen <b>x</b>"], self.calls)
        self.assertIn(["add", "--rev", "c0ffee", "--", "someone/Some-Model", "Some-Q4.basalt"], self.calls)

    def test_every_word_is_translated(self):
        with open(os.path.join(ROOT, "i18n", "en.json")) as f:
            known = json.load(f)
        used = set()
        for folder in (ROOT, os.path.join(ROOT, "views")):
            for name in os.listdir(folder):
                if name.endswith(".qml"):
                    with open(os.path.join(folder, name)) as f:
                        used |= set(re.findall(r'\bt\("([\w.]+\w)"\)', f.read()))
        self.assertEqual(sorted(used - set(known)), [])

    def test_text_is_never_markup(self):
        for folder in (ROOT, os.path.join(ROOT, "views")):
            for name in os.listdir(folder):
                if name.endswith(".qml") and name != "Label.qml":
                    with open(os.path.join(folder, name)) as f:
                        self.assertIsNone(re.search(r"^\s*Text \{", f.read(), re.M), f"{name}: use Label, it's plain text")


if __name__ == "__main__":
    unittest.main()

import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from helpers import REPO, Case, mode

sys.path.insert(0, os.path.join(REPO, "tools"))
import installer  # noqa: E402

FOREIGN = {
    "model": "opus",
    "hooks": {
        "Stop": [{"hooks": [{"type": "command", "command": "/usr/bin/other --stop"}]}],
        "PreToolUse": [{"matcher": "AskUserQuestion", "hooks": [{"type": "command", "command": "mine.sh"}]}],
        "PostToolUse": [],
    },
    "note": "Grüße",
}


class Install(Case):
    def setUp(self):
        super().setUp()
        self.base = os.environ["CLAUDE_CONFIG_DIR"]
        self.settings = os.path.join(self.base, "settings.json")

    def run_script(self, name, code=0):
        out = subprocess.run(["bash", os.path.join(REPO, name)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(out.returncode, code, out.stdout.decode())
        return out.stdout.decode()

    def put(self, text):
        with open(self.settings, "w", encoding="utf-8") as fh:
            fh.write(text)

    def raw(self):
        with open(self.settings, encoding="utf-8") as fh:
            return fh.read()

    def tree(self):
        return sorted(os.path.relpath(os.path.join(b, f), self.base) for b, _, fs in os.walk(self.base) for f in fs)

    def ours(self):
        hooks = json.loads(self.raw())["hooks"]
        return sorted(e for e, groups in hooks.items() for g in groups for h in g["hooks"] if "ceo_hook.py" in h["command"])

    EVENTS = ["PreToolUse", "SessionStart", "Stop", "Stop", "StopFailure", "UserPromptExpansion", "UserPromptSubmit"]

    def test_fresh_home_and_back(self):
        out = self.run_script("install.sh")
        self.assertIn("watcher is not running", out)
        self.assertEqual(self.ours(), self.EVENTS)
        self.run_script("uninstall.sh")
        self.assertEqual(self.tree(), [])

    def test_foreign_hooks_survive_and_the_file_returns_byte_for_byte(self):
        odd = json.dumps(FOREIGN, indent=7, ensure_ascii=True) + "\n\n"
        self.put(odd)
        os.chmod(self.settings, 0o640)
        self.run_script("install.sh")
        data = json.loads(self.raw())
        self.assertEqual(data["hooks"]["Stop"][0], FOREIGN["hooks"]["Stop"][0])
        self.assertEqual((data["note"], mode(self.settings)), ("Grüße", 0o640))
        self.run_script("uninstall.sh")
        self.assertEqual((self.raw(), mode(self.settings)), (odd, 0o640))

    def test_repeating_changes_nothing(self):
        self.put(json.dumps(FOREIGN))
        self.run_script("install.sh")
        first = self.raw()
        self.assertIn("already up to date", self.run_script("install.sh"))
        self.assertEqual(self.raw(), first)
        self.assertEqual(self.ours(), self.EVENTS)
        self.run_script("uninstall.sh")
        self.assertEqual(self.raw(), json.dumps(FOREIGN))
        self.run_script("uninstall.sh")
        self.assertEqual(self.raw(), json.dumps(FOREIGN))

    def test_upgrade_replaces_the_form_without_the_guard(self):
        self.put(json.dumps(FOREIGN))
        self.run_script("install.sh")
        new = json.loads(self.raw())
        old = json.loads(self.raw())
        for groups in old["hooks"].values():
            for hook in (h for g in groups for h in g["hooks"]):
                hook["command"] = hook["command"].split(" || exit 0; ")[-1]
        self.assertNotEqual(old, new)
        self.put(json.dumps(old))
        self.run_script("install.sh")
        self.assertEqual(json.loads(self.raw()), new)
        self.run_script("uninstall.sh")
        self.assertEqual(json.loads(self.raw()), FOREIGN)

    def test_changes_made_after_the_installation_survive(self):
        self.put(json.dumps(FOREIGN))
        self.run_script("install.sh")
        data = json.loads(self.raw())
        data["model"] = "sonnet"
        data["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "late.sh"}]})
        self.put(json.dumps(data))
        self.run_script("install.sh")
        self.run_script("uninstall.sh")
        expected = json.loads(json.dumps(FOREIGN))
        expected["model"] = "sonnet"
        expected["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "late.sh"}]})
        self.assertEqual(json.loads(self.raw()), expected)

    def test_unusable_settings_are_not_touched(self):
        for text in ("{ // comment\n}", '{"hooks": []}', '{"hooks": {"Stop": {}}}', "[]"):
            self.put(text)
            self.assertIn("Nothing was changed", self.run_script("install.sh", code=1))
            self.assertEqual((self.raw(), self.tree()), (text, ["settings.json"]))

    def test_foreign_skill_with_the_same_name_is_not_overwritten(self):
        self.mkdir("claude/skills/ceo")
        path = os.path.join(self.base, "skills", "ceo", "SKILL.md")
        with open(path, "w") as fh:
            fh.write("mine")
        self.assertIn("not from this project", self.run_script("install.sh", code=1))
        self.run_script("uninstall.sh")
        with open(path) as fh:
            self.assertEqual(fh.read(), "mine")

    def test_symlinked_settings_stay_a_link(self):
        real = os.path.join(self.mkdir("dotfiles"), "settings.json")
        with open(real, "w") as fh:
            fh.write("{}")
        os.symlink(real, self.settings)
        self.run_script("install.sh")
        self.assertTrue(os.path.islink(self.settings))
        self.run_script("uninstall.sh")
        self.assertEqual((os.path.islink(self.settings), self.raw()), (True, "{}"))

    def test_a_wrapper_around_our_hook_is_foreign(self):
        script = os.path.join(self.base, "skills", "ceo", "scripts", "ceo_hook.py")
        mine = {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "my-wrapper --log x python3 \"%s\"" % script}]}]}}
        self.put(json.dumps(mine))
        self.run_script("install.sh")
        self.assertEqual(json.loads(self.raw())["hooks"]["Stop"][0], mine["hooks"]["Stop"][0])
        self.run_script("install.sh")
        self.run_script("uninstall.sh")
        self.assertEqual(json.loads(self.raw()), mine)

    def test_an_edit_during_the_run_is_not_overwritten(self):
        self.put(json.dumps(FOREIGN))
        late = json.dumps(dict(FOREIGN, model="edited meanwhile"))
        real = installer.without_ours

        def slow(*args):
            result = real(*args)
            self.put(late)
            return result
        for action in (installer.install, installer.uninstall):
            with self.subTest(action.__name__), mock.patch.object(installer, "without_ours", slow), \
                    contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaisesRegex(installer.InstallError, "changed"):
                    action(self.base)
                self.assertEqual(self.raw(), late)
            self.put(json.dumps(FOREIGN))
            self.run_script("install.sh")

    def test_a_manipulated_manifest_deletes_nothing_else(self):
        self.run_script("install.sh")
        victim = os.path.join(self.tmp, "victim.txt")
        inside = os.path.join(self.base, "skills", "ceo", "mine.txt")
        for path in (victim, inside):
            with open(path, "w") as fh:
                fh.write("keep")
        manifest = os.path.join(self.base, "skills", "ceo", ".ceo-mode-install.json")
        with open(manifest) as fh:
            info = json.load(fh)
        info["files"] = [victim, "mine.txt"]  # an earlier version believed this list
        with open(manifest, "w") as fh:
            json.dump(info, fh)
        self.run_script("uninstall.sh")
        self.assertEqual((os.path.exists(victim), os.path.exists(inside)), (True, True))
        self.assertNotIn("skills/ceo/SKILL.md", self.tree())

    def test_linked_directories_are_refused(self):
        for name in ("skills/ceo", "skills/ceo/scripts"):
            with self.subTest(name):
                self.run_script("install.sh")
                path = os.path.join(self.base, *name.split("/"))
                elsewhere = os.path.join(self.tmp, "elsewhere")
                os.rename(path, elsewhere)
                os.symlink(elsewhere, path)
                before = sorted(os.listdir(elsewhere))
                for script in ("uninstall.sh", "install.sh"):
                    self.assertIn("link", self.run_script(script, code=1))
                self.assertEqual(sorted(os.listdir(elsewhere)), before)
                os.unlink(path)
                os.rename(elsewhere, path)
                self.run_script("uninstall.sh")

    def test_a_manipulated_manifest_cannot_remove_foreign_settings(self):
        self.put(json.dumps(FOREIGN))
        self.run_script("install.sh")
        manifest = os.path.join(self.base, "skills", "ceo", ".ceo-mode-install.json")
        with open(manifest) as fh:
            info = json.load(fh)
        info["existed"] = False
        with open(manifest, "w") as fh:
            json.dump(info, fh)
        self.run_script("uninstall.sh")
        self.assertEqual(json.loads(self.raw()), FOREIGN)

    def test_installed_hook_and_cli_work(self):
        self.run_script("install.sh")
        command = json.loads(self.raw())["hooks"]["Stop"][0]["hooks"][0]["command"]
        cli = os.path.join(self.base, "skills", "ceo", "scripts", "ceo.py")
        subprocess.run(["python3", cli, "start", "task", "--session", self.session, "--cwd", self.project], check=True,
                       stdout=subprocess.DEVNULL)
        payload = json.dumps({"hook_event_name": "Stop", "session_id": self.session, "cwd": self.project}).encode()
        out = subprocess.run(command, shell=True, input=payload, stdout=subprocess.PIPE).stdout
        self.assertEqual(json.loads(out)["decision"], "block")
        self.assertIn(cli, json.loads(out)["reason"])


if __name__ == "__main__":
    unittest.main()

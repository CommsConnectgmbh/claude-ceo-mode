import json
import os
import subprocess
import unittest

from helpers import REPO, Case, mode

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

    EVENTS = ["PreToolUse", "SessionStart", "Stop", "StopFailure", "UserPromptExpansion"]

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

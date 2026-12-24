"""The repository is consistent in itself."""

import ast
import json
import os
import re
import subprocess
import unittest

from helpers import REPO, SCRIPTS


def read(*parts):
    with open(os.path.join(REPO, *parts), encoding="utf-8") as fh:
        return fh.read()


class Repo(unittest.TestCase):
    def test_plugin_files_fit_together(self):
        plugin, market = json.loads(read(".claude-plugin", "plugin.json")), json.loads(read(".claude-plugin", "marketplace.json"))
        self.assertEqual([p["name"] for p in market["plugins"]], [plugin["name"]])
        self.assertIn('"%s:ceo"' % plugin["name"], read("skills", "ceo", "scripts", "ceo_hook.py"))
        self.assertIn("## %s" % plugin["version"], read("CHANGELOG.md"))
        for groups in json.loads(read("hooks", "hooks.json"))["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    path = hook["command"].split('"')[1].replace("${CLAUDE_PLUGIN_ROOT}", REPO)
                    self.assertTrue(os.path.isfile(path), path)

    def test_hook_script_handles_exactly_the_registered_events(self):
        import ceo_hook
        registered = set(json.loads(read("hooks", "hooks.json"))["hooks"])
        self.assertEqual(registered, set(ceo_hook.HANDLERS) | {"UserPromptExpansion", "UserPromptSubmit"})

    def test_installer_knows_every_script(self):
        listed = set(re.findall(r'"(ceo\w*\.py)"', read("tools", "installer.py")))
        self.assertEqual(listed, {n for n in os.listdir(SCRIPTS) if n.endswith(".py")})

    def test_only_standard_library(self):
        allowed = {"argparse", "ast", "contextlib", "copy", "datetime", "fcntl", "fnmatch", "hashlib", "hmac", "json",
                   "msvcrt", "os", "re", "secrets", "shutil", "signal", "stat", "subprocess", "sys", "tempfile",
                   "threading", "time", "zoneinfo"}
        own = {n[:-3] for n in os.listdir(SCRIPTS)}
        for path in [os.path.join(SCRIPTS, n) for n in os.listdir(SCRIPTS) if n.endswith(".py")] + [
                os.path.join(REPO, "tools", "installer.py")]:
            with open(path, encoding="utf-8") as fh:
                for node in ast.walk(ast.parse(fh.read())):
                    names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                        [node.module] if isinstance(node, ast.ImportFrom) else []
                    self.assertLessEqual(set(names), allowed | own, path)

    def test_documented_settings_exist(self):
        import ceo_core
        text = read("docs", "configuration.md")
        for key, value in ceo_core.DEFAULTS.items():
            for name in ([key + "." + k for k in value] if isinstance(value, dict) else [key]):
                self.assertIn("`%s`" % name, text)

    def test_missing_script_never_blocks_a_prompt(self):
        # python3 ends with 2 for a missing file, and 2 blocks a prompt
        for groups in json.loads(read("hooks", "hooks.json"))["hooks"].values():
            for hook in (h for g in groups for h in g["hooks"]):
                done = subprocess.run(hook["command"], shell=True, env=dict(os.environ, CLAUDE_PLUGIN_ROOT="/nonexistent"),
                                      stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
                self.assertEqual((done.returncode, done.stdout), (0, b""))

    def test_skill_never_puts_the_task_on_a_command_line(self):
        skill = read("skills", "ceo", "SKILL.md")
        self.assertNotIn('ceo start "', skill)
        self.assertIn("ceo start --task-file", skill)

    def test_skill_shows_free_text_in_single_quotes_only(self):
        commands = re.findall(r"`(ceo [^`\n]*)`", read("skills", "ceo", "SKILL.md"))
        self.assertGreater(len(commands), 10)
        self.assertEqual([c for c in commands if '"' in c], [])

    def test_start_in_words_is_documented(self):
        self.assertIn("CEO mode", read("README.md").split("## Usage")[1])
        self.assertIn("CEO-Modus auch in Worten", read("README.de.md"))

    def test_documented_commands_match_the_defaults(self):
        import ceo_core
        text = read("docs", "configuration.md")
        for name, command in ceo_core.DEFAULTS["commands"].items():
            self.assertIn("| `commands.%s` | `%s` |" % (name, " ".join(command)), text)

    def test_actions_are_pinned_and_read_only(self):
        text = read(".github", "workflows", "ci.yml")
        uses = re.findall(r"uses:\s*(\S+)", text)
        self.assertTrue(uses)
        for ref in uses:
            self.assertRegex(ref, r"@[0-9a-f]{40}$")
        self.assertIn("permissions:\n  contents: read", text)


if __name__ == "__main__":
    unittest.main()

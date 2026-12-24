"""When a run may end, and as what."""

import os
import unittest
from unittest import mock

from helpers import Case, agents, core


class SameState(Case):
    """Done means: every check and the review vouch for the same files."""

    def setUp(self):
        super().setUp()
        self.init_git()
        self.run_id = self.start()

    def test_a_check_that_builds_once_leads_to_a_second_round(self):
        self.gate(check="echo run >> ../rounds; test ! -e built.txt || test -s built.txt", outcome="first")
        self.gate(check="echo same > built.txt", outcome="builds")
        out = self.ceo("review")
        self.assertIn("g2 changed files", out)
        with open(os.path.join(self.tmp, "rounds")) as fh:
            self.assertEqual(len(fh.readlines()), 2)
        self.assertIn("DONE", self.ceo("finish"))

    def test_an_earlier_check_broken_by_a_later_one_is_found(self):
        self.gate(check="test ! -e built.txt", outcome="clean")
        self.gate(check="echo same > built.txt", outcome="builds")
        self.assertIn("checks fail", self.ceo("review", code=2))
        self.assertEqual(self.calls("codex"), [])

    def test_a_check_that_always_changes_files_is_named_and_does_not_loop(self):
        self.gate(check="echo x >> grows.txt", outcome="grows")
        self.gate(check="test -d .", outcome="fine")
        out = self.ceo("review", code=2)
        self.assertIn("g1 changes files every time", out)
        self.assertNotIn("g2 changes", out)
        self.assertIn("ignore", out)
        self.assertEqual(self.calls("codex"), [])
        with open(os.path.join(self.project, "grows.txt")) as fh:
            self.assertEqual(len(fh.readlines()), 2)

    def test_a_check_that_repairs_the_files_proves_nothing_about_the_others(self):
        self.gate(check="echo same > built.txt", outcome="builds")
        self.ceo("review")
        self.write("built.txt", "edited")
        self.ceo("check")  # brings back exactly the approved files, but passed on others
        self.assertIn("present state", self.ceo("finish", code=1))
        self.assertEqual(self.fire()["decision"], "block")
        self.ceo("review")
        self.assertIn("DONE", self.ceo("finish"))

    def test_ignored_output_is_no_change(self):
        self.write(".gitignore", "grows.txt\n")
        self.gate(check="echo x >> grows.txt", outcome="grows")
        self.ceo("review")
        self.assertIn("DONE", self.ceo("finish"))

    def test_the_report_names_the_state_that_done_applies_to(self):
        self.gate(check="test -d .")
        self.ceo("review")
        self.assertNotIn("Applies to", self.ceo("status"))
        fingerprint, commit = core.work_state(self.state())["hash"], self.git("rev-parse", "HEAD").strip()
        self.ceo("finish")
        self.git("commit", "-q", "--allow-empty", "-m", "later")
        out = self.ceo("status")
        self.assertIn(fingerprint[:16], out)
        self.assertIn(commit[:12], out)

    def test_a_change_after_the_fingerprint_prevents_done(self):
        self.gate(check="test -d .")
        self.ceo("review")
        real, seen = core.work_state, []

        def work_state(st):
            value = real(st)
            if not seen:
                self.write("base.txt", "changed right after the first look")
            seen.append(1)
            return value
        with mock.patch.object(core, "work_state", work_state):
            self.assertEqual(self.fire()["decision"], "block")
        self.assertEqual(self.state()["status"], "active")


class Incomplete(Case):
    """Without git, too: what was not seen completely is never called done."""

    def setUp(self):
        super().setUp()
        self.start()
        self.gate()
        self.write("done.txt")

    def test_many_files_are_still_covered(self):
        with mock.patch.object(core, "WALK_MAX_FILES", 3):
            for n in range(6):
                self.write("f%d.txt" % n)
            self.ceo("review")
            self.write("zz-last.txt", "1")
            self.assertIn("VOID", self.ceo("status"))
            self.ceo("review")
            self.write("zz-last.txt", "2")
            self.assertEqual(self.fire()["decision"], "block")
            self.ceo("review")
            self.assertIn("DONE", self.ceo("finish"))

    def test_too_large_a_tree_is_refused_with_a_way_out(self):
        self.ceo("review")
        with mock.patch.object(core, "WALK_LIMIT", 0, create=True):
            self.assertEqual(self.fire()["decision"], "block")
            out = self.ceo("review", code=2)
            self.ceo("finish", code=1)
        self.assertIn("git", out)
        self.assertIn("folder", out)
        self.assertEqual(self.state()["status"], "active")

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "needs an unreadable directory")
    def test_unreadable_directory_is_refused(self):
        closed = self.mkdir("project/closed")
        os.chmod(closed, 0)
        self.addCleanup(os.chmod, closed, 0o700)
        self.assertIn("closed", self.ceo("review", code=2))

    def test_dependencies_are_left_out(self):
        self.mkdir("project/node_modules/a")
        self.write("node_modules/a/1.js")
        self.ceo("review")
        self.write("node_modules/a/2.js")
        self.assertIn("DONE", self.ceo("finish"))


class Blockers(Case):
    def setUp(self):
        super().setUp()
        self.run_id = self.start()
        self.gate()
        self.gate(check="test -f key", outcome="uploaded")
        self.write("done.txt")

    def test_reason_and_needs_must_say_something(self):
        for reason, needs in (("", "login"), ("no account", "  ")):
            self.assertIn("needs a reason", self.ceo("block", "g2", "--reason", reason, "--needs", needs, code=2))
        self.assertIsNone(self.state()["gates"][1].get("blocked"))

    def test_blocked_needs_the_other_gates_to_pass_on_the_present_files(self):
        self.ceo("check", "g1")
        self.ceo("block", "g2", "--reason", "no account", "--needs", "login")
        os.unlink(os.path.join(self.project, "done.txt"))
        self.ceo("finish", code=1)
        self.assertEqual(self.fire()["decision"], "block")
        self.assertEqual(self.state()["status"], "active")
        self.write("done.txt")
        self.ceo("check", "g1")
        self.assertIn("BLOCKED", self.fire()["systemMessage"])

    def test_blocked_needs_a_known_state_of_the_files(self):
        self.ceo("block", "g2", "--reason", "no account", "--needs", "login")
        with mock.patch.object(core, "WALK_LIMIT", 0):
            self.ceo("check", "g1")
            self.ceo("finish", code=1)
        self.assertEqual(self.state()["status"], "active")

    def test_a_rejected_blocker_keeps_the_run_open_until_a_review_agrees(self):
        os.environ["FAKE_CODEX"] = "reject,approve"
        self.ceo("block", "g2", "--reason", "too hard", "--needs", "help")
        self.ceo("review", code=1)
        self.assertIn("FINDING", self.fire()["reason"])
        self.ceo("decide", "still blocked", "--why", "voids the verdict")
        self.assertEqual(self.fire()["decision"], "block")
        self.ceo("finish", code=1)
        self.ceo("review")
        self.assertIn("BLOCKED", self.fire()["systemMessage"])

    def test_a_rejected_blocker_ends_as_stalled_not_as_a_loop(self):
        os.environ["FAKE_CODEX"] = "reject"
        self.ceo("block", "g2", "--reason", "too hard", "--needs", "help")
        self.ceo("review", code=1)
        out = [self.fire() for _ in range(6)]
        self.assertEqual([r.get("decision") for r in out], ["block"] * 5 + [None])
        self.assertEqual(self.state()["status"], "stalled")

    def test_a_handoff_follows_the_same_rules(self):
        self.ceo("check", code=1)
        answer = {"summary": "s", "decisions": [], "blocked": [
            {"gate": "g1", "reason": "r", "needs": "n"}, {"gate": "g2", "reason": " ", "needs": "n"},
            {"gate": "g9", "reason": "r", "needs": "n"}]}
        with mock.patch.object(agents, "call", return_value=("x", None)), \
                mock.patch.object(agents, "find_json", return_value=answer):
            agents.handoff(self.run_id, "codex", core.load_config())
        self.assertEqual([g.get("blocked") for g in self.state()["gates"]], [None, None])


if __name__ == "__main__":
    unittest.main()

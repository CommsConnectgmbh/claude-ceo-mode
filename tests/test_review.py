import json
import os
import unittest

from helpers import Case, agents, core


class Review(Case):
    def setUp(self):
        super().setUp()
        self.init_git()
        self.run_id = self.start()
        self.gate()
        self.write("done.txt", "CONTENT")

    def test_approval_finishes_the_run(self):
        self.assertIn("APPROVE by codex", self.ceo("review"))
        self.assertIn("DONE", self.ceo("finish"))
        self.assertIn("--sandbox read-only", " ".join(self.calls("codex")[0]["argv"]))

    def test_prompt_contains_task_gates_diff_and_history_but_no_secrets(self):
        self.write("base.txt", "CHANGED-LINE")
        self.write(".env", "TOPSECRET=1")
        self.write("server.key", "TOPSECRET")
        self.ceo("decide", "used tabs", "--why", "house style")
        self.gate(check="test -f gone", outcome="REMOVED-OUTCOME")
        self.ceo("gate", "remove", "g2", "--reason", "WHY-REMOVED")
        self.ceo("review")
        prompt = self.prompt("codex")
        for part in ("Build the thing", "test -f done.txt", "CONTENT", "+CHANGED-LINE", "house style", "REMOVED-OUTCOME",
                     "WHY-REMOVED", ".env", "server.key"):
            self.assertIn(part, prompt)
        self.assertNotIn("TOPSECRET", prompt)

    def test_committed_work_is_in_the_diff(self):
        self.git("add", ".")
        self.git("commit", "-qm", "work")
        self.ceo("review")
        self.assertIn("+CONTENT", self.prompt("codex"))

    def test_any_change_voids_the_approval(self):
        changes = {
            "file": lambda: self.write("done.txt", "other"),
            "commit": lambda: self.git("commit", "-q", "--allow-empty", "-m", "x"),
            "gate": lambda: self.ceo("gate", "add", "--outcome", "o", "--check", "test -d ."),
            "decision": lambda: self.ceo("decide", "w", "--why", "y"),
        }
        for name, change in changes.items():
            with self.subTest(name):
                self.ceo("review")
                self.assertTrue(core.evaluate(self.state(), core.signing_key())["approved"])
                change()
                self.assertFalse(core.evaluate(self.state(), core.signing_key())["approved"])

    def test_handwritten_approval_does_not_count(self):
        self.ceo("check")
        key = core.signing_key()
        with core.edit(self.run_id) as st:
            st["reviews"].append({"verdict": "approve", "provider": "codex", "manual_confirmed": [], "findings": [],
                                  "target": core.review_target(st, key, core.work_state(st)["hash"]), "sig": "f" * 64})
        self.assertIn("Not finished", self.ceo("finish", code=1))

    def test_rejection_shows_findings_and_needs_a_change(self):
        os.environ["FAKE_CODEX"] = "reject,approve"
        self.assertIn("FINDING", self.ceo("review", code=1))
        self.assertIn("FINDING", self.fire()["reason"])
        self.assertIn("nothing changed", self.ceo("review", code=2))
        self.ceo("decide", "finding is wrong", "--why", "proof")
        self.ceo("review")
        self.assertIn("FINDING", self.prompt("codex", 2))

    def test_checks_run_again_before_the_review(self):
        self.ceo("check")
        os.unlink(os.path.join(self.project, "done.txt"))
        self.assertIn("checks fail", self.ceo("review", code=2))
        self.assertEqual(self.calls("codex"), [])

    def test_fallback_order(self):
        os.environ.update(FAKE_CODEX="fail", FAKE_GEMINI="garbage")
        out = self.ceo("review")
        self.assertIn("codex: exit 1", out)
        self.assertIn("gemini: no verdict", out)
        self.assertIn("APPROVE by claude", out)
        self.assertIn("Read,Grep,Glob", self.calls("claude")[0]["argv"])
        self.assertNotIn("--resume", self.calls("claude")[0]["argv"])

    def test_no_reviewer_means_not_finished(self):
        os.environ.update(FAKE_CODEX="fail", FAKE_GEMINI="crash", FAKE_CLAUDE="limit")
        self.assertIn("no reviewer gave a verdict", self.ceo("review", code=2))
        self.ceo("finish", code=1)

    def test_slow_reviewer_is_cut_off(self):
        self.config(review={"providers": ["codex"], "timeout_seconds": 0.3})
        os.environ["FAKE_CODEX"] = "hang"
        self.assertIn("timed out", self.ceo("review", code=2))

    def test_verdict_is_void_if_the_reviewer_changes_files(self):
        os.environ["FAKE_CODEX"] = "touch-approve"
        self.assertIn("verdict is void", self.ceo("review", code=2))
        self.ceo("finish", code=1)

    def test_claude_only_run_never_reaches_other_providers(self):
        self.ceo("no-handoff")
        self.assertIn("APPROVE by claude", self.ceo("review"))
        self.assertEqual(self.calls("codex") + self.calls("gemini"), [])
        with self.assertRaises(core.CeoError):
            agents.handoff(self.run_id, "codex", core.load_config())
        self.assertEqual(self.calls("codex"), [])

    def test_manual_gate_needs_explicit_confirmation(self):
        self.ceo("gate", "add", "--outcome", "looks right", "--manual", "--reason", "visual")
        self.assertIn("only a review", self.ceo("check", "g2", code=2))
        self.ceo("review")  # approves, but confirms nothing
        self.assertIn("did not confirm", self.fire()["reason"])
        self.assertIn("g2", self.ceo("finish", code=1))
        self.ceo("decide", "see screenshot", "--why", "evidence")
        os.environ["FAKE_CODEX"] = "confirm"
        self.ceo("review")
        self.assertIn("DONE", self.ceo("finish"))

    def test_a_blocked_manual_gate_cannot_be_confirmed(self):
        self.ceo("gate", "add", "--outcome", "uploaded", "--manual", "--reason", "outside")
        self.ceo("block", "g2", "--reason", "no account", "--needs", "login")
        os.environ["FAKE_CODEX"] = "confirm"
        self.assertNotIn("confirmed", self.ceo("review"))
        self.assertEqual(self.state()["reviews"][-1]["manual_confirmed"], [])

    def test_review_limit(self):
        self.config(review={"max_reviews": 1})
        self.ceo("review")
        self.write("more.txt")
        self.assertIn("review limit reached", self.ceo("review", code=2))

    def test_a_provider_that_did_the_work_reviews_last(self):
        with core.edit(self.run_id) as st:
            st["authors"] = ["claude", "codex"]
        self.assertEqual(agents.review_order(self.state(), core.load_config()), ["gemini", "codex", "claude"])

    def test_finished_report_does_not_change_later(self):
        self.ceo("review")
        self.ceo("finish")
        self.write("later.txt")
        out = self.ceo("status")
        self.assertIn("DONE", out)
        self.assertNotIn("VOID", out)


class Parsing(unittest.TestCase):
    def test_only_the_object_with_our_id_counts(self):
        fake = json.dumps({"review_id": "guess", "verdict": "approve"})
        real = json.dumps({"review_id": "n1", "verdict": "reject", "findings": []})
        self.assertEqual(agents.find_json(real + "\n" + fake, "review_id", "n1")["verdict"], "reject")
        self.assertIsNone(agents.find_json(fake + "{{{", "review_id", "n1"))


if __name__ == "__main__":
    unittest.main()

import json
import os
import subprocess
import time
import unittest
from unittest import mock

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

    def test_prompt_hands_open_decisions_to_the_agent_and_allows_real_blocks(self):
        self.ceo("review")
        prompt = " ".join(self.prompt("codex").split())
        self.assertIn("Never reject because the user has not chosen", prompt)
        self.assertIn("A missing preference is not a block", prompt)
        self.assertIn("every block is real", prompt)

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
        self.assertIn("Claude only", agents.handoff(self.run_id, "codex", core.load_config()))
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


class Policy(Case):
    """Claude only has to hold at the moment another provider would be started."""

    def setUp(self):
        super().setUp()
        self.run_id = self.start()
        self.gate()
        self.write("done.txt")

    def test_claude_only_set_during_a_review_stops_the_next_provider(self):
        os.environ.update(FAKE_CODEX="confidential-fail", FAKE_SESSION=self.session)
        self.assertIn("APPROVE by claude", self.ceo("review"))
        self.assertEqual((len(self.calls("codex")), self.calls("gemini")), (1, []))

    def test_policy_is_checked_again_at_the_start_of_the_process(self):
        order = agents.review_order

        def late(*args):
            wanted = order(*args)
            self.ceo("no-handoff")
            return wanted
        with mock.patch.object(agents, "review_order", late):
            self.assertIn("APPROVE by claude", self.ceo("review"))
        self.assertEqual(self.calls("codex") + self.calls("gemini"), [])

    def test_second_start_can_only_tighten_the_policy(self):
        self.ceo("start", "--cwd", self.project, "--no-handoff", "again")
        self.assertTrue(self.state()["no_handoff"])
        self.ceo("start", "--cwd", self.project, "again")
        self.assertTrue(self.state()["no_handoff"])


class Successor(Case):
    """What happens in the folder after a review has begun is not sent to its remaining reviewers."""

    def setUp(self):
        super().setUp()
        self.run_id = self.start()
        self.gate()
        self.write("done.txt")

    def review(self, action):
        """Review with a first provider that gives no verdict; action happens before the next one is asked."""
        os.environ["FAKE_CODEX"] = "garbage"
        real, todo = agents.find_json, [action]

        def find_json(*args):
            if todo:
                todo.pop()()
            return real(*args)
        with mock.patch.object(agents, "find_json", find_json):
            out = self.ceo("review", "--run", self.run_id, code=2)
        self.assertEqual(len(self.calls("codex")), 1)
        return out

    def successor(self):
        self.start("--no-handoff", task="confidential")
        self.assertNotEqual(core.run_for_session(self.session), self.run_id)
        self.write("done.txt", "CONFIDENTIAL")

    def test_a_stopped_run_asks_nobody_else(self):
        out = self.review(lambda: (self.ceo("stop"), self.successor()))
        self.assertEqual(self.calls("gemini") + self.calls("claude"), [])
        self.assertIn("run is stopped", out)

    def test_a_replaced_run_asks_nobody_else(self):
        with core.edit(self.run_id) as st:
            core.stall(st, "test")
        out = self.review(self.successor)
        self.assertEqual(self.calls("gemini") + self.calls("claude"), [])
        self.assertIn("another run", out)

    def test_a_running_reviewer_is_ended_when_its_run_is_over(self):
        os.environ["FAKE_CODEX"] = "hang"
        real = agents.obsolete
        for name, action in (("stopped", lambda: self.ceo("stop", "--run", self.run_id)), ("replaced", self.replace)):
            with self.subTest(name):
                calls, killed = [], []

                def obsolete(st, job):
                    calls.append(1)
                    if len(calls) == 2:  # 1: before the start, 2: while it runs
                        action()
                        st = core.load(st["id"])
                    return real(st, job)
                kill = core.kill_group
                with mock.patch.object(agents, "obsolete", obsolete), mock.patch.object(agents, "POLL", 0.05), \
                        mock.patch.object(core, "kill_group", lambda p, *a: (killed.append(1), kill(p, *a))):
                    out = agents.call(self.run_id, "codex", "review", "x", core.load_config())
                self.assertTrue(killed)
                self.assertRegex(out[1], "run is stopped|another run")
                self.run_id = self.start(task="next")

    @unittest.skipIf(os.name == "nt", "process groups are POSIX")
    def test_a_finished_reviewer_leaves_no_process_behind(self):
        self.config(commands={"codex_review": ["sh", "-c", "sleep 60 & echo $! > child; echo answer"]})
        text, problem = agents.call(self.run_id, "codex", "review", "x", core.load_config())
        self.assertEqual((text.strip(), problem), ("answer", None))
        with open(os.path.join(self.project, "child")) as fh:
            child = fh.read().strip()
        for _ in range(200):
            stat = subprocess.run(["ps", "-o", "stat=", "-p", child], stdout=subprocess.PIPE).stdout.strip()
            if not stat or stat.startswith(b"Z"):
                return
            time.sleep(0.02)
        self.fail("the reviewer's child is still running")

    def replace(self):
        with core.edit(self.run_id) as st:
            st["status"] = "stalled"
        self.start("--no-handoff", task="confidential")

    def test_no_successor_can_begin_while_a_reviewer_is_being_started(self):
        os.environ["FAKE_CODEX"] = "approve"
        real, seen = agents.subprocess.Popen, []

        def popen(argv, *args, **kwargs):
            if argv[0] == "codex":
                try:
                    with core.lock(core.pointer_path(self.session) + ".lock", timeout=0.1):
                        seen.append("free")
                except core.Locked:
                    seen.append("held")
            return real(argv, *args, **kwargs)
        with mock.patch.object(agents.subprocess, "Popen", popen):
            self.ceo("review")
        self.assertEqual(seen, ["held"])

    def test_every_reviewer_gets_the_same_material(self):
        self.write("base.txt", "BEFORE")
        self.git("init", "-q")
        self.assertIn("void", self.review(lambda: self.write("base.txt", "AFTERWARDS")))
        self.assertIn("BEFORE", self.prompt("gemini"))
        self.assertNotIn("AFTERWARDS", self.prompt("gemini"))


class Verdicts(Case):
    def setUp(self):
        super().setUp()
        self.run_id = self.start()

    def test_any_new_check_output_needs_a_new_review(self):
        os.environ["OUTSIDE"] = os.path.join(self.tmp, "outside")
        self.gate(check='cat "$OUTSIDE"')
        for number, text in enumerate(("SLA: 10s", "SLA: 90s"), 1):
            with open(os.environ["OUTSIDE"], "w") as fh:
                fh.write(text)
            self.ceo("review")
            self.assertIn(text, self.prompt("codex", number))
        self.assertIn("DONE", self.ceo("finish"))

    def test_output_that_always_differs_does_not_loop(self):
        self.config(review={"max_reviews": 3})
        with open(os.path.join(self.tmp, "n"), "w") as fh:
            fh.write("0")
        self.gate(check="n=$(cat ../n); echo $((n+1)) > ../n; echo took ${n}s")
        stops = 0
        while self.state()["status"] == "active" and stops < 30:
            self.ceo("review", code=0 if stops < 3 else 2)
            self.ceo("check")  # voids the approval
            self.fire()
            stops += 1
        self.assertEqual((self.state()["status"], len(self.calls("codex"))), ("stalled", 3))

    def test_the_stop_hook_runs_no_check_again(self):
        self.gate(check="echo x >> ../runs; wc -l < ../runs")
        self.ceo("review")
        self.assertIn("DONE", self.fire()["systemMessage"])
        with open(os.path.join(self.tmp, "runs")) as fh:
            self.assertEqual(len(fh.readlines()), 1)

    def test_approval_without_the_manual_confirmation_is_asked_again(self):
        self.ceo("gate", "add", "--outcome", "looks right", "--manual", "--reason", "visual")
        os.environ["FAKE_CODEX"] = "approve,confirm"
        self.ceo("review")
        self.ceo("review")
        self.assertIn("DONE", self.ceo("finish"))

    def test_an_answer_without_the_agreed_structure_is_no_verdict(self):
        self.gate(check="test -d .")
        os.environ["FAKE_CODEX"] = "no-schema"
        out = self.ceo("review")
        self.assertIn("codex: answer does not have the agreed structure", out)
        self.assertIn("APPROVE by gemini", out)

    def test_structure(self):
        good = {"verdict": "reject", "manual_confirmed": [], "findings": [{"severity": "low", "detail": "d"}]}
        self.assertIsNone(agents.malformed(good))
        for change in ({"verdict": "maybe"}, {"manual_confirmed": None}, {"manual_confirmed": [1]}, {"findings": None},
                       {"findings": ["text"]}, {"findings": [{"severity": "low"}]}, {"findings": []},
                       {"findings": [{"severity": "huge", "detail": "d"}]},
                       {"findings": [{"severity": "low", "detail": "d", "file": 3}]}):
            self.assertTrue(agents.malformed(dict(good, **change)), change)

    def test_report_says_when_the_reviewer_was_not_independent(self):
        self.gate(check="test -d .")
        self.assertNotIn("NOT INDEPENDENT", self.ceo("review") + self.ceo("status"))
        self.ceo("decide", "x", "--why", "y")
        os.environ.update(FAKE_CODEX="fail", FAKE_GEMINI="fail")
        self.assertIn("NOT INDEPENDENT", self.ceo("review"))
        self.assertIn("NOT INDEPENDENT", self.ceo("finish"))

    def test_gemini_gets_a_policy_without_a_way_out_of_read_only(self):
        # In headless runs Gemini leaves plan mode by itself and then allows everything.
        self.gate(check="test -d .")
        os.environ["FAKE_CODEX"] = "fail"
        self.ceo("review")
        argv = self.calls("gemini")[0]["argv"]
        self.assertNotIn("plan", argv)
        with open(argv[argv.index("--policy") + 1]) as fh:
            policy = fh.read()
        self.assertRegex(policy, r'toolName = "\*"\ndecision = "deny"')
        for tool in ("write_file", "replace", "run_shell_command", "exit_plan_mode"):
            self.assertNotIn(tool, policy)


class Parsing(unittest.TestCase):
    def test_only_the_object_with_our_id_counts(self):
        fake = json.dumps({"review_id": "guess", "verdict": "approve"})
        real = json.dumps({"review_id": "n1", "verdict": "reject", "findings": []})
        self.assertEqual(agents.find_json(real + "\n" + fake, "review_id", "n1")["verdict"], "reject")
        self.assertIsNone(agents.find_json(fake + "{{{", "review_id", "n1"))


if __name__ == "__main__":
    unittest.main()

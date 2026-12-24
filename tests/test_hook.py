import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

from helpers import SCRIPTS, Case, core, hook

TASK = {"id": "b1", "type": "shell", "status": "running", "description": "test suite", "command": "make test"}


class Stop(Case):
    def finishable(self):
        self.gate()
        self.write("done.txt")
        self.ceo("check")

    def test_holds_an_unfinished_run(self):
        self.start()
        out = self.fire()
        self.assertEqual(out["decision"], "block")
        self.assertIn("No gates exist yet", out["reason"])
        self.gate()
        self.assertIn("g1 [open] done.txt exists", self.fire()["reason"])

    def test_other_sessions_are_untouched(self):
        self.start()
        before = self.state()
        for event in ("Stop", "SessionStart", "StopFailure", "PreToolUse"):
            self.assertIsNone(self.fire(event, session_id="somebody-else", tool_name="AskUserQuestion", error="rate_limit"))
        self.assertEqual(self.state(), before)
        self.assertEqual(len(os.listdir(os.path.join(core.home(), "sessions"))), 2)  # pointer and its lock

    def test_without_any_state_nothing_is_created(self):
        self.assertIsNone(self.fire())
        self.assertFalse(os.path.exists(core.home()))

    def test_passed_checks_without_review_do_not_release(self):
        self.start()
        self.finishable()
        out = self.fire()
        self.assertEqual(out["decision"], "block")
        self.assertIn("no valid review", out["reason"])

    def test_releases_as_done_with_valid_review(self):
        self.start()
        self.finishable()
        self.ceo("review")
        out = self.fire()
        self.assertNotIn("decision", out)
        self.assertIn("DONE", out["systemMessage"])
        self.assertEqual(self.state()["status"], "done")
        self.assertIsNone(self.fire())

    def test_stale_review_does_not_release(self):
        self.start()
        self.finishable()
        self.ceo("review")
        self.write("later.txt")
        self.assertEqual(self.fire()["decision"], "block")
        self.assertIn("VOID", self.ceo("status"))

    def test_releases_as_blocked_when_only_blocked_gates_remain(self):
        self.start()
        self.finishable()
        self.gate(check="test -f key", outcome="uploaded")
        self.assertEqual(self.fire()["decision"], "block")
        self.ceo("block", "g2", "--reason", "no account", "--needs", "store login")
        out = self.fire()
        self.assertNotIn("decision", out)
        self.assertIn("BLOCKED (not finished", out["systemMessage"])
        self.assertIn("store login", out["systemMessage"])

    def test_stalls_visibly_and_never_as_done(self):
        self.start()
        self.gate()
        results = [self.fire() for _ in range(6)]
        self.assertEqual([r.get("decision") for r in results], ["block"] * 5 + [None])
        self.assertIn("STALLED (not finished)", results[-1]["systemMessage"])
        self.assertNotIn("DONE", results[-1]["systemMessage"])
        self.assertEqual(self.state()["status"], "stalled")

    def test_only_real_progress_resets_the_counter(self):
        self.start()
        self.gate()
        self.write("a.txt", "1")
        for _ in range(4):
            self.fire()
        os.utime(os.path.join(self.project, "a.txt"), (1, 1))
        self.ceo("decide", "talk", "--why", "no progress")
        self.fire()
        self.assertEqual(self.state()["progress"]["blocks"], 5)
        self.write("a.txt", "2")
        self.assertEqual(self.fire()["decision"], "block")
        self.assertEqual(self.state()["progress"]["blocks"], 1)
        self.write("a.txt", "1")  # back to a known state is not progress
        self.fire()
        self.assertEqual(self.state()["progress"]["blocks"], 2)

    def test_endless_busywork_ends_too(self):
        self.config(max_blocks_total=7)
        self.start()
        self.gate()
        for n in range(7):
            self.write("a.txt", str(n))
            self.assertEqual(self.fire()["decision"], "block")
        self.write("a.txt", "x")
        self.assertIn("STALLED", self.fire()["systemMessage"])

    def test_releases_before_the_cap_of_claude_code(self):
        self.config(max_blocks_without_progress=100)
        self.assertEqual(hook.block_limit(core.load_config()), 6)
        os.environ["CLAUDE_CODE_STOP_HOOK_BLOCK_CAP"] = "4"
        self.assertEqual(hook.block_limit(core.load_config()), 2)
        os.environ["CLAUDE_CODE_STOP_HOOK_BLOCK_CAP"] = "0"
        self.assertEqual(hook.block_limit(core.load_config()), 100)

    def test_background_work_is_questioned_once_then_awaited(self):
        self.start()
        self.gate()
        first = self.fire(background_tasks=[TASK])
        self.assertIn("background work is still running", first["reason"])
        second = self.fire(background_tasks=[TASK])
        self.assertNotIn("decision", second)
        self.assertIn("not finished", second["systemMessage"])
        self.assertEqual(self.state()["status"], "active")
        self.assertEqual(self.fire(background_tasks=[])["decision"], "block")

    def test_background_work_that_never_ends_is_not_awaited_forever(self):
        self.config(max_background_wait_seconds=600)
        self.start()
        self.gate()
        self.fire(background_tasks=[TASK])
        self.assertNotIn("decision", self.fire(background_tasks=[TASK]))
        self.clock += 601
        out = [self.fire(background_tasks=[TASK]) for _ in range(6)]
        self.assertEqual(out[0]["decision"], "block")
        self.assertIn("Do not wait", out[0]["reason"])
        self.assertEqual(self.state()["status"], "stalled")

    def test_stopping_again_does_not_extend_the_wait(self):
        self.config(max_background_wait_seconds=600)
        self.start()
        self.gate()
        self.fire(background_tasks=[TASK])
        for _ in range(2):
            self.clock += 250
            self.assertNotIn("decision", self.fire(background_tasks=[TASK]))
        self.clock += 101  # 601 seconds since the task was first seen
        out = [self.fire(background_tasks=[TASK]) for _ in range(5)]
        self.assertEqual([r.get("decision") for r in out], ["block"] * 4 + [None])
        self.assertEqual(self.state()["status"], "stalled")

    def test_new_work_beside_an_old_server_may_be_awaited(self):
        self.config(max_background_wait_seconds=600)
        self.start()
        self.gate()
        self.fire(background_tasks=[TASK])
        self.clock += 601
        both = [TASK, dict(TASK, id="b2", description="long build")]
        self.assertEqual(self.fire(background_tasks=both)["decision"], "block")
        self.assertNotIn("decision", self.fire(background_tasks=both))

    def test_the_session_is_woken_when_the_wait_is_over(self):
        self.config(max_background_wait_seconds=600)
        self.start()
        self.gate()
        payload = {"hook_event_name": "Stop", "session_id": self.session, "background_tasks": [TASK]}

        def sleep(seconds):
            self.clock += 200
        with mock.patch.object(hook.time, "sleep", sleep):
            self.assertIsNone(hook.wake(dict(payload, background_tasks=[])))
            begin = self.clock
            self.fire(background_tasks=[TASK])
            self.assertIsNone(hook.wake(payload))  # was held back, so nobody is waiting
            self.fire(background_tasks=[TASK])
            self.assertIn("test suite", hook.wake(payload))
            self.assertEqual(self.clock, begin + 600)
            self.assertIsNone(hook.wake(payload))  # only once

    def test_the_waking_hook_ends_with_the_code_claude_code_expects(self):
        payload = json.dumps({"hook_event_name": "Stop", "session_id": self.session, "background_tasks": [TASK]})
        for message, code in ((None, 0), ("wake up", 2)):
            with mock.patch.object(hook, "wake", return_value=message), mock.patch("sys.stdin", io.StringIO(payload)), \
                    mock.patch("sys.argv", ["ceo_hook.py", "wake"]), \
                    mock.patch("sys.stderr", new_callable=io.StringIO) as err:
                self.assertEqual(hook.main(), code)
            self.assertEqual(err.getvalue().strip(), message or "")
        with open(os.path.join(os.path.dirname(SCRIPTS), "..", "..", "hooks", "hooks.json")) as fh:
            waking = json.load(fh)["hooks"]["Stop"][0]["hooks"][1]
        self.assertTrue(waking["asyncRewake"] and waking["command"].endswith(" wake"))

    def test_ended_background_work_and_recurring_jobs_are_no_excuse(self):
        self.start()
        cron = {"id": "c", "schedule": "0 9 * * *", "recurring": True}
        for _ in range(2):
            out = self.fire(background_tasks=[dict(TASK, status="completed")], session_crons=[cron])
            self.assertEqual(out["decision"], "block")

    def test_planning_and_subagents_are_not_held(self):
        self.start("--plan")
        self.assertIsNone(self.fire())
        self.ceo("begin")
        self.assertIsNone(self.fire(agent_id="sub"))
        self.assertEqual(self.fire()["decision"], "block")


class FailOpen(Case):
    def run_hook(self, text):
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "ceo_hook.py")], input=text.encode(),
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.assertEqual((out.returncode, out.stderr), (0, b""))
        return json.loads(out.stdout) if out.stdout else None

    def test_broken_state_locks_nobody_in(self):
        run_id = self.start()
        payload = json.dumps({"hook_event_name": "Stop", "session_id": self.session, "cwd": self.project})
        self.assertEqual(self.run_hook(payload)["decision"], "block")
        for broken in ("", "{", "[]", '{"schema": 1}', "null", '{"schema":1,"id":"%s","gates":[1]}' % run_id):
            with open(core.state_path(run_id), "w") as fh:
                fh.write(broken)
            out = self.run_hook(payload)
            self.assertNotIn("decision", out)
            self.assertIn("not held back", out["systemMessage"])
        with open(core.pointer_path(self.session), "w") as fh:
            fh.write("../../../etc")
        self.assertNotIn("decision", self.run_hook(payload))

    def test_broken_input_is_silent_or_visible_but_never_blocks(self):
        for text in ("", "no json", "[]", "{}", '{"hook_event_name": "Unknown"}'):
            self.assertNotIn("decision", self.run_hook(text) or {})

    def test_a_held_lock_does_not_trap(self):
        run_id = self.start()
        real = core.lock
        with real(os.path.join(core.run_dir(run_id), "state.lock")), \
                mock.patch.object(core, "lock", lambda path, timeout=10: real(path, 0)), \
                mock.patch("sys.stdin", io.StringIO(json.dumps({"hook_event_name": "Stop", "session_id": self.session}))), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            hook.main()
        self.assertNotIn("decision", json.loads(out.getvalue()))


class Questions(Case):
    def decision(self):
        out = self.fire("PreToolUse", tool_name="AskUserQuestion")
        return out and out["hookSpecificOutput"]["permissionDecision"]

    def test_denied_while_active_allowed_while_planning_and_afterwards(self):
        self.assertIsNone(self.decision())
        self.start("--plan")
        self.assertIsNone(self.decision())
        self.ceo("begin")
        self.assertEqual(self.decision(), "deny")
        self.assertIsNone(self.fire("PreToolUse", tool_name="Bash"))
        self.ceo("stop")
        self.assertIsNone(self.decision())


class Command(Case):
    def type(self, args, name="ceo"):
        return self.fire("UserPromptExpansion", command_name=name, command_args=args)

    def test_task_is_stored_word_for_word(self):
        task = 'Fix "it" $(rm -rf x) `y`\nand the rest'
        self.assertIn("Do not call 'start'", self.type(task)["hookSpecificOutput"]["additionalContext"])
        st = self.state()
        self.assertEqual((st["task"], st["status"], st["no_handoff"]), (task, "active", False))

    def test_flags(self):
        self.type("--no-handoff plan build it")
        st = self.state()
        self.assertEqual((st["task"], st["status"], st["no_handoff"]), ("build it", "planning", True))

    def test_words_that_only_begin_like_commands_are_tasks(self):
        self.type("stop the server from leaking")
        self.assertEqual(self.state()["task"], "stop the server from leaking")

    def test_stop_status_resume(self):
        self.assertIn("no CEO run", self.type("stop")["reason"])
        self.type("task")
        self.assertIn("ACTIVE", self.type("status")["reason"])
        self.assertIn("stopped", self.type("stop")["reason"])
        self.assertEqual(self.state()["status"], "stopped")
        self.assertIsNone(self.fire())
        self.type("resume")
        self.assertEqual(self.fire()["decision"], "block")

    def test_second_task_is_added_not_replaced(self):
        self.type("first")
        self.type("--no-handoff second")
        st = self.state()
        self.assertEqual((st["task"], st["amendments"][0]["text"], st["no_handoff"]), ("first", "second", True))

    def test_a_busy_run_is_never_replaced_by_a_new_one(self):
        self.type("--no-handoff first")
        run_id, real = core.run_for_session(self.session), core.lock
        with real(os.path.join(core.run_dir(run_id), "state.lock")), \
                mock.patch.object(core, "lock", lambda path, timeout=10: real(path, 0)):
            out = self.type("confidential addition")
        self.assertEqual((core.list_runs(), core.run_for_session(self.session)), ([run_id], run_id))
        self.assertEqual(out["decision"], "block")
        self.assertIn("nothing was started or added", out["reason"])
        self.assertIn("try again", out["reason"])
        self.type("confidential addition")
        st = self.state()
        self.assertEqual((len(st["amendments"]), st["no_handoff"]), (1, True))

    def test_empty_and_foreign_commands(self):
        self.assertIn("usage", self.type("")["reason"])
        self.assertIsNone(self.type("task", name="oceon"))
        self.assertIsNone(self.type("task", name="other:ceo"))
        self.assertIsNone(core.run_for_session(self.session))


class SessionEvents(Case):
    def test_session_start_updates_the_owner_and_reminds(self):
        self.start()
        os.environ["CLAUDE_PID"] = str(os.getpid())
        out = self.fire("SessionStart", source="resume")
        self.assertIn("unfinished CEO run", out["hookSpecificOutput"]["additionalContext"])
        self.assertTrue(core.alive(self.state()["owner"]))
        self.assertNotIn("WARNING", json.dumps(out))

    def test_session_start_warns_while_another_agent_works(self):
        run_id = self.start()
        other = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(other.communicate)
        with core.edit(run_id) as st:
            st["runner"] = dict(core.identify(other.pid), kind="codex")
        self.assertIn("codex", self.fire("SessionStart")["systemMessage"])
        self.assertTrue(self.state()["runner"]["yield"])  # the watcher has to end its child

    def test_limit_is_remembered_with_its_reset_time(self):
        self.start()
        transcript = self.write("t.jsonl", json.dumps({
            "isApiErrorMessage": True, "error": "rate_limit",
            "quotaLimits": {"status": "rejected", "resetsAt": self.clock + 5000}}) + "\n")
        self.fire("StopFailure", error="rate_limit", transcript_path=transcript)
        self.assertEqual(self.state()["limit"]["until"], self.clock + 5060)
        self.fire()  # a normal stop shows that requests work again
        self.assertIsNone(self.state()["limit"])
        self.fire("StopFailure", error="server_error")
        self.assertIsNone(self.state()["limit"])


class PlainWords(Case):
    def note(self, prompt):
        out = self.fire("UserPromptSubmit", prompt=prompt)
        return out and out["hookSpecificOutput"]["additionalContext"]

    def test_ceo_mode_in_words_points_to_the_skill(self):
        for prompt in ("CEO-Modus: bau das fertig", "please do it in CEO mode", "mach das im ceo modus", "do this as CEO",
                       "arbeite als CEO weiter", "/Users/x/project/app.py crashes, fix it in CEO mode",
                       "/tmp/spec.md bitte im CEO-Modus umsetzen", "Mach die Webseite fertig, als CEO",
                       "Bau das als CEO", "Als CEO: mach die Webseite fertig", "bitte als CEO weitermachen",
                       "work as CEO and finish the app", "work on app.py as CEO", "Please take over as CEO"):
            self.assertIn("invoke the skill", self.note(prompt) or "", prompt)

    def test_everything_else_is_left_alone(self):
        for prompt in ("/ceo build it", "/ceo-mode:ceo build in CEO mode", "/compact CEO mode", "ask the CEO",
                       "videomode", "", "such as CEO and CFO", "Send the figures to Anna as well as the CEO",
                       "Tell me as soon as the CEO replies", "Write the letter as the CEO would sign it",
                       "She was appointed as CEO of Acme last year", "Er wurde 2019 als CEO bestellt",
                       "What does Anna do as CEO of Acme?", "build a page for roles such as CEO",
                       "Anna works as CEO and CFO"):
            self.assertIsNone(self.note(prompt), prompt)

    def test_quiet_while_a_run_exists(self):
        self.start()
        self.assertIsNone(self.note("CEO mode, go on"))
        self.ceo("stop")
        self.assertIn("invoke the skill", self.note("CEO mode for the next task"))


if __name__ == "__main__":
    unittest.main()

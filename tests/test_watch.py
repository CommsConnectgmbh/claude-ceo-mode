import json
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

from helpers import SCRIPTS, Case, core

import ceo_limits as limits
import ceo_watch


class Watch(Case):
    def setUp(self):
        super().setUp()
        self.lines = []
        dead = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.start("--pid", str(dead.pid))
        dead.communicate()
        self.run_id = core.run_for_session(self.session)
        self.gate()
        self.clock += 1000

    def watcher(self, **watch):
        config = core.load_config()
        config["watch"].update(watch)
        return ceo_watch.Watcher(config, self.lines.append, poll=0.05)

    def once(self, **watch):
        self.watcher(**watch).once()
        self.clock += 1000
        return self.state()

    def modes(self, **names):
        os.environ.update({"FAKE_" + k.upper(): v for k, v in names.items()})

    def living(self):
        proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(proc.communicate)
        return proc


class Resume(Watch):
    def test_dead_session_is_continued_until_done(self):
        os.environ.update(CLAUDE_CODE_SESSION_ID="outer", CLAUDECODE="1")
        self.modes(claude="finish")
        st = self.once()
        self.assertEqual(st["status"], "done", self.lines)
        call = self.calls("claude")[0]
        self.assertEqual(call["argv"][:3], ["-p", "--resume", self.session])
        self.assertEqual(call["cwd"], self.project)
        self.assertEqual(call["claude_env"], ["CLAUDE_CONFIG_DIR"])
        self.assertIn("Build the thing", self.prompt("claude"))

    def test_no_permission_flags_by_default(self):
        self.modes(claude="idle")
        self.once()
        self.assertNotRegex(" ".join(self.calls("claude")[0]["argv"]), "dangerously|permission|allow")

    def test_living_owner_is_left_alone(self):
        with core.edit(self.run_id) as st:
            st["owner"] = core.identify(self.living().pid)
        self.clock += 1000
        self.once()
        self.assertEqual(self.calls("claude"), [])
        self.assertIn("owner process", self.lines[-1])

    def test_reused_pid_does_not_count_as_alive(self):
        with core.edit(self.run_id) as st:
            st["owner"] = {"pid": self.living().pid, "start": "Thu Jan 1 00:00:00 1970"}
        self.clock += 1000
        self.modes(claude="idle")
        self.once()
        self.assertEqual(len(self.calls("claude")), 1)

    def test_session_open_in_an_unknown_process_is_left_alone(self):
        folder = self.mkdir("claude/sessions")
        with open(os.path.join(folder, "1.json"), "w") as fh:
            json.dump({"pid": self.living().pid, "sessionId": self.session}, fh)
        self.once()
        self.assertEqual(self.calls("claude"), [])

    def test_session_visible_in_the_process_list_is_left_alone(self):
        proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()", "--resume", self.session],
                                stdin=subprocess.PIPE)
        self.addCleanup(proc.communicate)
        self.once()
        self.assertEqual(self.calls("claude"), [])

    def test_unknown_owner_and_fresh_changes_are_left_alone(self):
        with core.edit(self.run_id) as st:
            st["owner"] = None
        self.assertEqual(self.watcher().decide(self.state()), ("skip", "changed moments ago"))
        self.once()
        self.once()
        self.assertEqual(self.calls("claude"), [])
        self.assertIn("owner process unknown", self.lines[-1])

    def test_two_watchers_start_one_process(self):
        self.modes(claude="idle")
        threads = [threading.Thread(target=self.watcher().supervise, args=(self.run_id,)) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(self.calls("claude")), 1)

    def test_other_states_are_ignored(self):
        for status in ("planning", "stopped", "stalled", "done", "blocked"):
            with core.edit(self.run_id) as st:
                st["status"] = status
            self.clock += 1000
            self.once()
        self.assertEqual(self.calls("claude"), [])

    def test_crashes_without_progress_end_as_stalled(self):
        self.modes(claude="crash")
        for _ in range(5):
            st = self.once()
        self.assertEqual(st["status"], "stalled")
        self.assertEqual(len(self.calls("claude")), 3)
        self.assertIn("STALLED, not finished", " ".join(self.lines))

    def test_crashes_with_progress_go_on(self):
        self.modes(claude="partial,partial,partial,partial,finish")
        for _ in range(5):
            st = self.once()
        self.assertEqual(st["status"], "done", self.lines)

    def test_total_limit(self):
        self.modes(claude="partial")
        for _ in range(4):
            st = self.once(max_resumes_total=2)
        self.assertEqual((st["status"], len(self.calls("claude"))), ("stalled", 2))

    def test_silent_child_is_ended(self):
        self.modes(claude="hang")
        self.once(idle_timeout_seconds=0.2)
        self.assertIn("no output for too long", " ".join(self.lines))
        self.assertIsNone(self.state()["runner"])
        self.assertIsNone(core.session_in_use(self.session))

    def test_missing_program_ends_as_stalled(self):
        self.config(commands={"claude_resume": ["/nonexistent/claude"]})
        for _ in range(4):
            st = self.once()
        self.assertEqual(st["status"], "stalled")

    def test_child_of_a_dead_watcher_is_evaluated_first(self):
        log = os.path.join(core.run_dir(self.run_id), "old.jsonl")
        with open(log, "w") as fh:
            fh.write(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
                "status": "rejected", "resetsAt": self.clock + 9000}}) + "\n")
        with core.edit(self.run_id) as st:
            st["runner"] = {"pid": 2 ** 22 + 1, "start": "gone", "kind": "claude", "log": log}
        self.once()
        self.assertEqual(self.calls("claude"), [])
        self.assertIsNotNone(self.state()["limit"])

    def test_broken_run_does_not_stop_the_others(self):
        broken = "20200101-000000-abcdef"
        core.private_dir(core.run_dir(broken))
        with open(core.state_path(broken), "w") as fh:
            fh.write("{")
        self.modes(claude="finish")
        self.assertEqual(self.once()["status"], "done")

    def test_dry_run_changes_nothing(self):
        before = self.state()
        self.watcher().once(dry_run=True)
        self.assertEqual(self.state(), before)
        self.assertIn("resume (no living process)", self.lines[-1])


class Claim(Watch):
    """Watcher, user and stop agree on one claim per session, and the user goes first."""

    def during_start(self, action):
        """Run action between the watcher's decision and the start of its process."""
        watcher, real = self.watcher(), core.work_state

        def work_state(st):
            with mock.patch.object(core, "work_state", real):
                action()
            return real(st)
        with mock.patch.object(core, "work_state", work_state):
            return watcher.supervise(self.run_id)

    def test_stop_during_the_start_wins(self):
        self.during_start(lambda: self.state()["status"] == "stopped" or self.ceo("stop"))
        self.assertEqual(self.calls("claude"), [])
        self.assertEqual(self.state()["status"], "stopped")

    def test_user_who_continues_during_the_start_wins(self):
        os.environ["CLAUDE_PID"] = str(self.living().pid)
        self.during_start(lambda: self.fire("SessionStart", source="resume"))
        self.assertEqual(self.calls("claude"), [])

    def test_stop_and_resume_wait_for_a_start_in_progress(self):
        self.modes(claude="hang")
        order, real = [], subprocess.Popen

        def popen(argv, **options):
            if "--resume" in argv:
                thread.start()
                time.sleep(0.3)
                order.append("started")
            return real(argv, **options)

        def stop():
            self.ceo("stop")
            order.append("stopped")
        thread = threading.Thread(target=stop)
        with mock.patch.object(ceo_watch.subprocess, "Popen", popen):
            self.once()
        thread.join()
        self.assertEqual(order, ["started", "stopped"])
        self.assertEqual(self.state()["status"], "stopped")  # and the child was ended, or once() would hang
        self.assertIsNone(core.session_in_use(self.session))

    def takeover(self, name, **watch):
        self.modes(**{name: "hang"})
        user = self.living()
        thread = threading.Thread(target=self.watcher(**watch).once)
        begun = time.monotonic()
        thread.start()
        while not self.calls(name) or (self.state().get("runner") or {}).get("kind") != name:
            time.sleep(0.02)
        os.environ["CLAUDE_PID"] = str(user.pid)
        self.assertIn(name, self.fire("SessionStart", source="resume")["systemMessage"])
        thread.join(20)
        self.assertLess(time.monotonic() - begun, 15)
        self.assertIsNone(core.proc_start(self.calls(name)[0]["pid"]))
        self.assertIsNone(user.poll())
        st = self.state()
        self.assertEqual((st["status"], st["runner"], st["owner"]["pid"]), ("active", None, user.pid))
        return st

    def test_user_who_continues_later_gets_the_session(self):
        self.assertEqual(self.takeover("claude")["watch"]["no_progress"], 0)

    def test_user_who_continues_during_a_handoff_gets_the_session(self):
        with core.edit(self.run_id) as st:
            st["limit"] = {"until": self.clock + 9000, "error": "rate_limit", "at": ""}
        self.clock += 1000
        with mock.patch.object(ceo_watch.agents, "POLL", 0.05):
            self.takeover("codex", on_limit="handoff")
        self.assertEqual(self.calls("gemini"), [])

    def test_a_replaced_run_is_left_alone(self):
        with open(core.pointer_path(self.session), "w") as fh:
            fh.write("20200101-000000-abcdef")
        self.watcher().once()
        self.assertEqual(self.calls("claude"), [])
        self.assertIn("another run", self.lines[-1])


class Damage(Watch):
    def test_damaged_details_are_reported_and_do_not_stop_the_loop(self):
        good = self.run_id
        path = core.state_path(good)
        for key, value in (("watch", {}), ("progress", {"seen": 1}), ("limit", {"until": "soon"}), ("owner", 5),
                           ("reviews", None), ("updated_at", "x"), ("authors", {})):
            with self.subTest(key):
                with open(path) as fh:
                    text = fh.read()
                with open(path, "w") as fh:
                    json.dump(dict(json.loads(text), **{key: value}), fh)
                with self.assertRaises(core.CorruptState):
                    core.load(good)
                with open(path, "w") as fh:
                    fh.write(text)

    def test_an_unexpected_error_in_one_run_does_not_end_the_watcher(self):
        first = self.run_id
        self.session = "second"
        self.start()
        second = core.run_for_session("second")
        self.clock += 1000
        watcher, real, seen = self.watcher(), ceo_watch.Watcher.decide, []

        def decide(self, st):
            seen.append(st["id"])
            if st["id"] == min(first, second):
                raise KeyError("no_progress")
            return "skip", "fine"

        class Done(Exception):
            pass
        with mock.patch.object(ceo_watch.Watcher, "decide", decide), \
                mock.patch.object(ceo_watch.time, "sleep", side_effect=Done), self.assertRaises(Done):
            watcher.forever()
        self.assertEqual(set(seen), {first, second})
        self.assertIn("internal problem", " ".join(self.lines))
        self.assertIsNotNone(real)

    def test_stalled_runs_are_reported_with_their_reason(self):
        with core.edit(self.run_id) as st:
            core.stall(st, "WHY-STALLED")
        self.watcher().once(only=self.run_id, dry_run=True)
        self.assertIn("WHY-STALLED", self.lines[-1])
        self.assertIn("/ceo resume", self.lines[-1])
        self.once()
        self.assertEqual(self.calls("claude"), [])


class Limit(Watch):
    def setUp(self):
        super().setUp()
        os.environ["FAKE_RESET"] = str(self.clock + 5000)

    def test_waits_for_the_reset_and_continues(self):
        self.modes(claude="limit,finish")
        st = self.once()
        self.assertEqual((st["status"], st["watch"]["no_progress"]), ("active", 0))
        self.once()
        self.assertEqual(len(self.calls("claude")), 1)
        self.assertEqual(self.calls("codex"), [])
        self.clock += 5000
        self.assertEqual(self.once()["status"], "done")

    def test_handoff_to_codex_finishes_the_run(self):
        self.modes(claude="limit", codex="work,approve", gemini="approve")
        st = self.once(on_limit="handoff")
        self.assertEqual(st["status"], "done", self.lines)
        self.assertEqual((len(self.calls("codex")), len(self.calls("gemini"))), (1, 1))  # not its own reviewer
        self.assertIn("workspace-write", self.calls("codex")[0]["argv"])
        self.assertEqual(st["decisions"][-1]["by"], "codex")
        for part in ("Build the thing", "test -f done.txt", "Working directory"):
            self.assertIn(part, self.prompt("codex"))

    def test_handoff_falls_back_to_gemini(self):
        self.modes(claude="limit", codex="fail,approve", gemini="work")
        st = self.once(on_limit="handoff")
        self.assertEqual(st["status"], "done", self.lines)
        self.assertEqual(st["authors"], ["claude", "codex", "gemini"])

    def test_failed_handoff_waits_for_claude(self):
        self.modes(claude="limit,finish", codex="fail,approve", gemini="fail")
        self.assertEqual(self.once(on_limit="handoff")["status"], "active")
        self.clock += 5000
        self.assertEqual(self.once(on_limit="handoff")["status"], "done", self.lines)
        self.assertIn("Meanwhile codex, gemini worked", self.prompt("claude", 2))

    def test_useless_handoffs_end_as_stalled(self):
        os.environ["FAKE_RESET"] = str(self.clock + 500000)
        self.modes(claude="limit", codex="idle")
        for _ in range(5):
            st = self.once(on_limit="handoff")
        # The first one turns the gate from open to failed, which is new; three more bring nothing.
        self.assertEqual((st["status"], len(self.calls("codex"))), ("stalled", 4))

    def test_claude_only_run_is_never_handed_over(self):
        self.ceo("no-handoff")
        self.clock += 1000
        self.modes(claude="limit")
        self.once(on_limit="handoff")
        self.assertEqual(self.calls("codex") + self.calls("gemini"), [])
        self.assertEqual(self.state()["status"], "active")

    def test_a_handoff_that_fails_before_its_start_does_not_occupy_the_run(self):
        real = ceo_watch.agents.handoff

        def claude_only(*args):
            self.ceo("no-handoff")
            return real(*args)
        for broken in (dict(new=claude_only), dict(side_effect=OSError("disk full"))):
            with self.subTest(broken):
                with core.edit(self.run_id) as st:
                    st["no_handoff"], st["limit"] = False, {"until": self.clock + 5000, "error": "rate_limit", "at": ""}
                self.clock += 1000
                with mock.patch.object(ceo_watch.agents, "handoff", **broken):
                    self.assertIsNone(self.once(on_limit="handoff")["runner"])
                self.assertEqual(self.calls("codex") + self.calls("gemini"), [])
                self.clock += 5000
        self.modes(claude="finish")
        self.assertEqual(self.once()["status"], "done", self.lines)

    def test_nothing_to_measure_means_no_handoff(self):
        self.ceo("gate", "remove", "g1", "--reason", "x")
        self.clock += 1000
        self.modes(claude="limit")
        self.once(on_limit="handoff")
        self.assertEqual(self.calls("codex"), [])

    def test_a_limit_that_never_ends_is_given_up(self):
        self.modes(claude="limit")
        for _ in range(4):
            os.environ["FAKE_RESET"] = "0"
            st = self.once(max_limit_retries=2, limit_retry_seconds=10)
        self.assertEqual((st["status"], len(self.calls("claude"))), ("stalled", 2))


class LimitParsing(unittest.TestCase):
    now = 1798113600.0  # Thu 2026-12-24 12:00 UTC

    def test_messages(self):
        cases = {
            "You've hit your session limit · resets 3:45pm (UTC)": 1798127100,
            "You've hit your weekly limit · resets 9am (Europe/Berlin) · out of usage credits": 1798185600,
            "You've hit your weekly limit · resets Mon 12:00am (UTC)": 1798416000,
            "You've hit your Opus limit · resets Jan 2 at 9am (UTC)": 1798880400,
        }
        for text, expected in cases.items():
            self.assertEqual(limits.from_text(text, self.now), expected, text)
        for text in ("no limit", "resets soon", "resets 9am (Mars/Base)"):
            self.assertIsNone(limits.from_text(text, self.now), text)

    def test_stream(self):
        event = {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected", "resetsAt": 5}}
        good, bad = {"type": "result", "is_error": False}, {"type": "result", "is_error": True, "result": "boom"}

        def judge(*lines):
            return limits.from_stream("noise\n" + "\n".join(map(json.dumps, lines)))
        self.assertEqual(judge(event, bad), (True, 5))
        self.assertEqual(judge(event, good), (False, None))
        self.assertEqual(judge(event), (True, 5))
        self.assertEqual(judge(bad), (False, None))
        self.assertEqual(judge(dict(bad, api_error_status=429)), (True, None))
        self.assertEqual(judge(dict(event, rate_limit_info={"status": "allowed", "resetsAt": 5})), (False, None))


class Program(Watch):
    def test_once_as_a_real_process(self):
        self.modes(claude="finish")
        out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "ceo_watch.py"), "--once"],
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(out.returncode, 0, out.stdout)
        # The real clock is behind the test clock, so the run counts as changed moments ago.
        self.assertIn(b"nothing to do (changed moments ago)", out.stdout)

    def test_broken_configuration_is_refused(self):
        for text in ("{", '{"watch": {"on_limit": "sometimes"}}'):
            with open(os.path.join(core.home(), "config.json"), "w") as fh:
                fh.write(text)
            out = subprocess.run([sys.executable, os.path.join(SCRIPTS, "ceo_watch.py"), "--once"],
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.assertEqual(out.returncode, 2, out.stdout)


if __name__ == "__main__":
    unittest.main()

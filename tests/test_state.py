import json
import os
import subprocess
import sys
import threading
import unittest
from unittest import mock

from helpers import SCRIPTS, Case, core, mode


class Files(Case):
    def test_state_is_private_and_outside_the_project(self):
        run_id = self.start()
        for path in (core.home(), core.run_dir(run_id), os.path.dirname(core.pointer_path("x"))):
            self.assertEqual(mode(path), 0o700, path)
        core.signing_key()
        for path in (core.state_path(run_id), core.pointer_path(self.session), os.path.join(core.home(), "key")):
            self.assertEqual(mode(path), 0o600, path)
        self.assertEqual(os.listdir(self.project), [])

    def test_parallel_writers_lose_nothing(self):
        run_id = self.start()

        def write(n):
            for i in range(10):
                with core.edit(run_id) as st:
                    st["decisions"].append({"what": "%d-%d" % (n, i), "why": ""})
        threads = [threading.Thread(target=write, args=(n,)) for n in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(self.state()["decisions"]), 40)

    def test_parallel_processes_lose_nothing(self):
        self.start()
        cmd = [sys.executable, os.path.join(SCRIPTS, "ceo.py"), "decide", "x", "--why", "y", "--session", self.session]
        procs = [subprocess.Popen(cmd, stdout=subprocess.DEVNULL) for _ in range(5)]
        self.assertEqual([p.wait() for p in procs], [0] * 5)
        self.assertEqual(len(self.state()["decisions"]), 5)

    def test_failed_edit_saves_nothing(self):
        run_id = self.start()
        with self.assertRaises(ZeroDivisionError), core.edit(run_id) as st:
            st["task"] = "changed"
            1 / 0
        self.assertEqual(self.state()["task"], "Build the thing")

    def test_run_id_cannot_leave_the_state_directory(self):
        for bad in ("../../etc", "", None, "20260101-000000-abcdef/../x"):
            with self.assertRaises(core.CeoError):
                core.run_dir(bad)


class Runs(Case):
    def test_second_start_keeps_the_active_run(self):
        first = self.start()
        self.assertIn("keeping it", self.ceo("start", "--cwd", self.project, "easier task"))
        self.assertEqual(core.run_for_session(self.session), first)
        self.assertEqual(self.state()["task"], "Build the thing")

    def test_a_crash_while_starting_leaves_no_active_run_without_its_session(self):
        class Crash(BaseException):
            pass
        real = core.write_atomic
        for survived in (0, 1):
            with self.subTest(survived):
                writes = []

                def write(path, data):
                    writes.append(path)
                    if len(writes) > survived:
                        raise Crash
                    real(path, data)
                with mock.patch.object(core, "write_atomic", write), self.assertRaises(Crash):
                    self.start()
                for run_id in core.list_runs():
                    if os.path.exists(core.state_path(run_id)):
                        self.assertEqual(core.run_for_session(self.session), run_id)
        self.start()
        self.assertEqual(self.state()["status"], "active")

    def test_session_is_required(self):
        self.assertIn("no session id", self.ceo("start", "task", "--session", "", code=2))

    def test_only_the_user_can_stop(self):
        self.start()
        os.environ["CLAUDECODE"] = "1"
        self.assertIn("only the user", self.ceo("stop", code=2))
        self.assertIn("only the user", self.ceo("resume", code=2))
        self.assertEqual(self.state()["status"], "active")
        del os.environ["CLAUDECODE"]
        self.ceo("stop")
        self.assertEqual(self.state()["status"], "stopped")

    def test_broken_config_never_drops_the_privacy_setting(self):
        self.config(no_handoff=True)
        self.start()
        self.assertTrue(self.state()["no_handoff"])
        with open(os.path.join(core.home(), "config.json"), "w") as fh:
            fh.write("{broken")
        self.assertIn("config.json is unusable", self.ceo("start", "t", "--session", "other", code=2))


class Gates(Case):
    def setUp(self):
        super().setUp()
        self.run_id = self.start()

    def status(self):
        return json.loads(self.ceo("status", "--json"))

    def test_gate_passes_only_through_its_own_check(self):
        self.gate()
        self.assertEqual(self.status()["gates"], {"g1": "open"})
        self.assertIn("FAIL g1", self.ceo("check", code=1))
        self.assertEqual(self.status()["gates"], {"g1": "failed"})
        self.write("done.txt")
        self.assertIn("PASS g1", self.ceo("check"))
        self.assertEqual(self.status()["gates"], {"g1": "passed"})

    def test_handwritten_evidence_does_not_count(self):
        self.gate()
        path = core.state_path(self.run_id)
        with open(path) as fh:
            st = json.load(fh)
        st["gates"][0]["evidence"] = {"gate_def": core.digest(core.gate_def(st["gates"][0])), "exit": 0, "note": None,
                                      "at": core.stamp(), "seconds": 1, "tail": "", "sig": "0" * 64}
        with open(path, "w") as fh:
            json.dump(st, fh)
        self.assertEqual(self.status()["gates"], {"g1": "open"})

    def test_failed_evidence_cannot_be_edited_into_a_pass(self):
        self.gate()
        self.ceo("check", code=1)
        with core.edit(self.run_id) as st:
            st["gates"][0]["evidence"]["exit"] = 0
        self.assertEqual(self.status()["gates"], {"g1": "open"})

    def test_evidence_of_another_run_does_not_count(self):
        self.gate()
        self.write("done.txt")
        self.ceo("check")
        evidence = self.state()["gates"][0]["evidence"]
        self.ceo("stop")
        self.start()
        self.gate()
        with core.edit(core.run_for_session(self.session)) as st:
            st["gates"][0]["evidence"] = evidence
        self.assertEqual(self.status()["gates"], {"g1": "open"})

    def test_changing_a_gate_voids_evidence_and_keeps_history(self):
        self.gate()
        self.write("done.txt")
        self.ceo("check")
        self.ceo("gate", "change", "g1", "--check", "test -d .", "--reason", "simpler")
        self.assertEqual(self.status()["gates"], {"g1": "open"})
        self.assertEqual(self.state()["gates"][0]["history"][0]["before"]["check"], "test -f done.txt")
        self.assertIn("changed 1 time", self.ceo("status"))

    def test_removed_gate_stays_visible(self):
        self.gate()
        self.ceo("gate", "remove", "g1", "--reason", "too hard")
        text = self.ceo("status")
        self.assertIn("[removed] g1", text)
        self.assertIn("too hard", text)
        self.assertEqual(self.gate(), "g2")

    def test_gate_rules(self):
        self.assertIn("must be able to fail", self.ceo("gate", "add", "--outcome", "x", "--check", " true ; ", code=2))
        self.assertIn("needs --check", self.ceo("gate", "add", "--outcome", "x", code=2))
        self.assertIn("needs --reason", self.ceo("gate", "add", "--outcome", "x", "--manual", code=2))

    def test_check_timeout_fails_and_ends_the_whole_command(self):
        self.ceo("gate", "add", "--outcome", "x", "--check", "sleep 30 & echo $! > pid; wait", "--timeout", "1")
        self.assertIn("timed out", self.ceo("check", code=1))
        with open(os.path.join(self.project, "pid")) as fh:
            self.assertIsNone(core.proc_start(int(fh.read())))

    def test_check_does_not_inherit_the_session(self):
        os.environ.update(CLAUDE_CODE_SESSION_ID=self.session, CLAUDECODE="1", CLAUDE_PID="1")
        self.gate(check='test -z "$CLAUDE_CODE_SESSION_ID$CLAUDECODE$CLAUDE_PID" && test -n "$CLAUDE_CONFIG_DIR"')
        self.ceo("check")

    def test_passed_gate_cannot_be_blocked_and_unblock_reopens_the_run(self):
        self.gate()
        self.gate(check="test -f key.txt", outcome="has key")
        self.write("done.txt")
        self.ceo("check", "g1")
        self.assertIn("already passed", self.ceo("block", "g1", "--reason", "r", "--needs", "n", code=2))
        self.ceo("block", "g2", "--reason", "no access", "--needs", "the key")
        self.assertIn("BLOCKED (not finished", self.ceo("finish", code=3))
        self.ceo("unblock", "g2")
        self.assertEqual(self.state()["status"], "active")

    def test_finish_needs_gates_and_review(self):
        self.assertIn("gates (none defined)", self.ceo("finish", code=1))
        self.gate()
        self.write("done.txt")
        self.ceo("check")
        text = self.ceo("finish", code=1)
        self.assertIn("a valid approving review", text)
        self.assertNotIn("DONE", text)


class Sessions(Case):
    """One session works on one run, and only its own Claude writes to it."""

    def test_an_old_run_cannot_come_back_beside_a_new_one(self):
        old = self.start()
        self.gate()
        self.ceo("stop")
        new = self.start()
        self.assertIn(new, self.ceo("resume", "--run", old, code=2))
        self.assertEqual(self.state(old)["status"], "stopped")
        self.ceo("stop")
        self.ceo("resume", "--run", old)
        self.assertEqual(core.run_for_session(self.session), old)  # the hooks follow the resumed run
        self.assertEqual(self.fire()["decision"], "block")

    def test_unblock_cannot_bring_an_old_run_back_either(self):
        old = self.start()
        self.gate()
        self.ceo("block", "g1", "--reason", "r", "--needs", "n")
        self.ceo("finish", code=3)
        self.start()
        self.assertIn("already works on", self.ceo("unblock", "g1", "--run", old, code=2))
        self.assertEqual(self.state(old)["status"], "blocked")

    def test_a_fork_that_remembers_the_old_session_id_cannot_write(self):
        run_id = self.start()
        self.gate()
        os.environ.update(CLAUDECODE="1", CLAUDE_CODE_SESSION_ID="the-fork")
        before = self.state(run_id)
        for args in (["check"], ["decide", "x", "--why", "y"], ["review"], ["finish"], ["start", "task"]):
            self.assertIn("another session", self.ceo(*args, code=2))
        self.assertEqual(self.state(run_id), before)
        self.ceo("status")  # reading is fine
        self.assertIsNone(self.fire(session_id="the-fork"))
        os.environ["CLAUDE_CODE_SESSION_ID"] = self.session
        self.ceo("check", code=1)

    def test_changing_the_directory_keeps_the_protection(self):
        self.start()
        self.gate()
        self.assertEqual(self.fire(cwd=self.mkdir("project/sub"))["decision"], "block")
        self.assertEqual(self.fire(cwd=self.mkdir("worktree"))["decision"], "block")


class ParallelChecks(Case):
    def test_exit_code_and_output_come_from_the_same_run(self):
        run_id = self.start()
        with open(os.path.join(self.tmp, "n"), "w") as fh:
            fh.write("0")
        self.gate(check="n=$(cat ../n); echo $((n+1)) > ../n; mkdir ../busy || exit 9; "
                        "echo begin $n; sleep 0.4; echo end $n; rmdir ../busy; exit $n")
        found = []

        def run():
            found.append(core.run_check(run_id, "g1", core.signing_key(), core.load_config()))
        threads = [threading.Thread(target=run) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        for evidence in found:
            n = evidence["exit"]
            self.assertEqual(evidence["tail"].split("\n")[:2], ["begin %d" % n, "end %d" % n])
        self.assertEqual(sorted(e["exit"] for e in found), [0, 1])


class WorkState(Case):
    def fingerprint(self):
        return core.work_state(self.state())["hash"]

    def test_git_content_counts_times_and_ignored_files_do_not(self):
        self.init_git()
        self.start()
        seen = [self.fingerprint()]
        os.utime(os.path.join(self.project, "base.txt"), (1, 1))
        self.assertEqual(self.fingerprint(), seen[0])
        self.write(".gitignore", "*.log\n")
        seen.append(self.fingerprint())
        self.write("a.log")
        self.assertEqual(self.fingerprint(), seen[1])
        self.write("new.txt", "1")
        seen.append(self.fingerprint())
        self.write("new.txt", "2")
        seen.append(self.fingerprint())
        self.write("base.txt", "changed")
        seen.append(self.fingerprint())
        self.git("add", ".")
        self.git("commit", "-qm", "x")
        seen.append(self.fingerprint())
        self.assertEqual(len(set(seen)), len(seen))
        self.assertNotIn("unavailable", seen)

    def test_plain_directory_and_unborn_repository(self):
        self.start()
        for prepare in (lambda: None, lambda: self.git("init", "-q")):
            prepare()
            self.write("a.txt", "1")
            first = self.fingerprint()
            os.utime(os.path.join(self.project, "a.txt"), (1, 1))
            self.assertEqual(self.fingerprint(), first)
            self.write("a.txt", "2")
            self.assertNotEqual(self.fingerprint(), first)

    def test_changes_inside_a_submodule_count(self):
        self.init_git()
        inner = self.mkdir("inner")
        run = lambda *a, cwd: subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-c",  # noqa: E731
                                              "protocol.file.allow=always", *a], cwd=cwd, check=True,
                                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        run("init", "-q", cwd=inner)
        run("commit", "-q", "--allow-empty", "-m", "x", cwd=inner)
        run("submodule", "add", inner, "sub", cwd=self.project)
        run("commit", "-qm", "sub", cwd=self.project)
        self.start()
        seen = [self.fingerprint()]
        for text in ("1", "2"):
            self.write("sub/new.txt", text)
            seen.append(self.fingerprint())
        self.assertEqual(len(set(seen)), 3)

    def test_own_state_inside_the_project_is_ignored(self):
        os.environ["CEO_HOME"] = os.path.join(self.project, "state")
        self.start()
        first = self.fingerprint()
        self.ceo("decide", "x", "--why", "y")
        self.assertEqual(self.fingerprint(), first)


class Processes(Case):
    def test_identity_includes_the_start_time(self):
        me = core.identify(os.getpid())
        self.assertTrue(core.alive(me))
        self.assertFalse(core.alive(dict(me, start="Thu Jan 1 00:00:00 1970")))
        child = subprocess.Popen([sys.executable, "-c", ""])
        child.wait()
        self.assertIsNone(core.identify(child.pid))
        self.assertFalse(core.alive(None))

    def test_a_zombie_is_dead(self):
        child = subprocess.Popen([sys.executable, "-c", "import os; os.write(1, b'x')"], stdout=subprocess.PIPE)
        child.stdout.read()
        for _ in range(200):
            if core.proc_start(child.pid) is None:
                break
        self.assertIsNone(core.proc_start(child.pid))
        child.stdout.close()
        child.wait()


if __name__ == "__main__":
    unittest.main()

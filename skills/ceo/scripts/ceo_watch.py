#!/usr/bin/env python3
"""ceo_watch.py: continue CEO runs whose Claude process is gone. Runs outside of Claude.

  ceo_watch.py --once     one pass, for launchd, systemd timers or cron
  ceo_watch.py            keep watching
  ceo_watch.py --dry-run  show what one pass would do

It adds no permission flags of its own. What a continued session may do is decided by your Claude
settings and by commands.claude_resume in config.json.
"""

import argparse
import os
import subprocess
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ceo_agents as agents  # noqa: E402
import ceo_core as core  # noqa: E402
import ceo_limits as limits  # noqa: E402

RESUME_PROMPT = """[ceo-mode watcher] The process that worked on this CEO run ended before the run was finished. \
Continue the task now. Check the real state of the files first; do not rely on memory. Nobody is there to answer \
questions. The run is over only when all gates have passed and the review approves, or the rest is blocked for a real \
reason. Use the ceo.py commands from the skill with --session %(session)s.
%(others)s
%(status)s
"""


class Watcher:
    def __init__(self, config, log=print, poll=2.0):
        self.config, self.watch, self.log, self.poll = config, config["watch"], log, poll

    # What to do with a run. Pure decision, no side effects.
    def decide(self, st):
        """Returns (action, why); action is skip, resume, handoff or stall."""
        now, watch = core.now(), st["watch"]
        if st["status"] != "active":
            return "skip", st["status"]
        for name in ("runner", "owner"):
            if core.alive(st.get(name)):
                return "skip", "%s process %s is alive" % (name, st[name]["pid"])
        if now - st["updated_at"] < self.watch["quiet_seconds"]:
            return "skip", "changed moments ago"
        pid = core.session_in_use(st["session"], st.get("config_dir") or os.path.expanduser("~/.claude"))
        if pid:
            return "skip", "session is open in process %s" % pid
        if not st.get("owner") and not st.get("runner"):
            return "skip", "owner process unknown; continue it once by hand: claude --resume %s" % st["session"]
        if watch["no_progress"] >= self.watch["max_resumes_without_progress"]:
            return "stall", "%d continuations in a row without progress" % watch["no_progress"]
        if watch["total"] >= self.watch["max_resumes_total"]:
            return "stall", "%d continuations in total" % watch["total"]
        if watch["limit_hits"] >= self.watch["max_limit_retries"]:
            return "stall", "usage limit still reached after %d attempts" % watch["limit_hits"]
        if now < watch["retry_at"]:
            return "skip", "next attempt at " + core.stamp(watch["retry_at"])
        if st.get("limit") and now < st["limit"]["until"]:
            if self.handoff_order(st):
                return "handoff", "usage limit until " + core.stamp(st["limit"]["until"])
            return "skip", "usage limit until " + core.stamp(st["limit"]["until"])
        return "resume", "no living process"

    def handoff_order(self, st):
        # Without gates there is nothing the result could be measured against.
        if self.watch["on_limit"] != "handoff" or not any(not g.get("removed") for g in st["gates"]):
            return []
        return [p for p in agents.allowed_providers(st, self.watch["handoff_providers"]) if p != "claude"]

    def supervise(self, run_id):
        """Handle one run for one pass. Holds the run's watch lock, so two watchers never act on it."""
        try:
            with core.lock(os.path.join(core.run_dir(run_id), "watch.lock"), timeout=0):
                self.absorb(run_id)
                action, why = self.decide(core.load(run_id))
                if action == "resume":
                    action, why = self.resume(run_id)
                if action == "handoff":
                    self.handoff(run_id, why)
                elif action == "stall":
                    self.stall(run_id, why)
                return action, why
        except core.Locked as exc:
            return "skip", str(exc)
        except core.CeoError as exc:
            self.log("%s: %s" % (run_id, exc))
            return "error", str(exc)

    def absorb(self, run_id):
        """A child that outlived an earlier watcher and has ended by now: evaluate it first."""
        st = core.load(run_id)
        runner = st.get("runner")
        if st["status"] == "active" and runner and not core.alive(runner):
            self.conclude(run_id, runner.get("log"), runner.get("kind"))

    def claim(self, run_id, kind, why):
        """Take the run under the state lock, after checking once more that nobody else has it."""
        key, work = core.signing_key(), core.work_state(core.load(run_id))
        with core.edit(run_id) as st:
            action, reason = self.decide(st)
            if action != kind:
                raise core.CeoError("not started, the situation changed: " + reason)
            st["runner"] = dict(core.identify(os.getpid()) or {}, kind="watcher")
            st["watch"]["total"] += 1
            core.is_progress(st, core.evaluate(st, key, work), st["watch"])  # note the starting point
            core.event(st, "watcher " + kind, why=why)
        return st

    def set_runner(self, run_id, pid, kind, log=None):
        with core.edit(run_id) as st:
            st["runner"] = dict(core.identify(pid) or {"pid": pid, "start": "gone"}, kind=kind, log=log)

    # Continue the Claude session.
    def resume(self, run_id):
        st = self.claim(run_id, "resume", "no living process")
        folder = core.private_dir(os.path.join(core.run_dir(run_id), "logs"))
        base = os.path.join(folder, "claude-%s-%d" % (time.strftime("%Y%m%d-%H%M%S"), st["watch"]["total"]))
        log, prompt = base + ".jsonl", base + ".prompt"
        others = [p for p in st["authors"] if p != "claude"]
        core.write_atomic(prompt, RESUME_PROMPT % {
            "session": st["session"], "status": core.describe(st, core.evaluate(st, core.signing_key())),
            "others": "Meanwhile %s worked on the files. Read the diff.\n" % ", ".join(others) if others else ""})
        argv = [a.replace("{session}", st["session"]) for a in self.config["commands"]["claude_resume"]]
        self.log("%s: continuing session %s" % (run_id, st["session"]))
        # Output goes to files, not pipes: the child survives if this watcher is stopped.
        try:
            with open(prompt, "rb") as stdin, core.open_private(log) as out, core.open_private(log + ".err") as err:
                proc = subprocess.Popen(argv, cwd=st["cwd"], stdin=stdin, stdout=out, stderr=err,
                                        env=core.clean_env(st), start_new_session=True)
        except OSError as exc:
            self.log("%s: cannot start %s: %s" % (run_id, argv[0], exc))
            return self.conclude(run_id, None, "claude")
        self.set_runner(run_id, proc.pid, "claude", log)
        self.wait(proc, log)
        self.log("%s: claude ended with exit %s" % (run_id, proc.returncode))
        return self.conclude(run_id, log, "claude")

    def wait(self, proc, log):
        """Wait without a total limit, but not for a process that has been silent for too long."""
        size, last = -1, time.monotonic()
        while True:
            try:
                proc.wait(timeout=self.poll)
                return
            except subprocess.TimeoutExpired:
                current = os.path.getsize(log)
                if current != size:
                    size, last = current, time.monotonic()
                elif time.monotonic() - last > self.watch["idle_timeout_seconds"]:
                    self.log("no output for too long, ending our own child %d" % proc.pid)
                    core.kill_group(proc)
                    return

    def conclude(self, run_id, log, worker):
        """Judge a run after a child has ended. Returns the next (action, why)."""
        key = core.signing_key()
        claude = worker == "claude"
        limited, reset = limits.from_stream(core.read_tail(log, 1 << 20)) if claude and log else (False, None)
        work = core.work_state(core.load(run_id))
        with core.edit(run_id) as st:
            # The hook of the ended child may have noted the limit as well, with a better reset time.
            hook_limit = claude and st.get("limit") and st["limit"]["until"] > core.now()
            st["runner"] = None
            if st["status"] != "active":
                self.log("%s: %s" % (run_id, st["status"]))
                return "ended", st["status"]
            ev = core.evaluate(st, key, work)
            outcome = core.settle(st, ev)
            if outcome:
                self.log("%s: %s" % (run_id, outcome))
                return "ended", outcome
            watch = st["watch"]
            if core.is_progress(st, ev, watch):
                watch["no_progress"] = watch["limit_hits"] = 0
            elif not (limited or hook_limit):
                watch["no_progress"] += 1
            if limited or hook_limit:
                watch["limit_hits"] += 1
                watch["total"] = max(0, watch["total"] - 1)  # a refused start is no continuation
                if not hook_limit or reset:
                    st["limit"] = {"until": limits.until(reset, self.config), "error": "rate_limit", "at": core.stamp()}
                until = core.stamp(st["limit"]["until"])
                if self.handoff_order(st):
                    return "handoff", "usage limit until " + until
                self.log("%s: usage limit, waiting until %s" % (run_id, until))
                return "wait", "usage limit until " + until
            watch["retry_at"] = core.now() + self.watch["backoff_seconds"] * 2 ** watch["no_progress"] \
                if watch["no_progress"] else 0
        if watch["no_progress"] >= self.watch["max_resumes_without_progress"]:
            return "stall", "%d continuations in a row without progress" % watch["no_progress"]
        return "open", "not finished yet"

    # Let another provider continue while Claude is limited.
    def handoff(self, run_id, why):
        key, work = core.signing_key(), core.work_state(core.load(run_id))
        with core.edit(run_id) as st:
            if st["status"] != "active" or core.alive(st.get("runner")) or core.alive(st.get("owner")):
                return
            core.is_progress(st, core.evaluate(st, key, work), st["watch"])
            order = self.handoff_order(st)
            st["runner"] = dict(core.identify(os.getpid()) or {}, kind="watcher")
            st["watch"]["total"] += 1
        worked = False
        for provider in order:
            self.log("%s: handing over to %s (%s)" % (run_id, provider, why))
            problem = agents.handoff(run_id, provider, self.config,
                                     lambda pid, name=provider: self.set_runner(run_id, pid, name))
            if not problem:
                worked = True
                break
            self.log("%s: %s failed: %s" % (run_id, provider, problem))
        if not worked:
            with core.edit(run_id) as st:
                st["runner"] = None
                # Try again after the pause, or with Claude as soon as the limit ends.
                st["watch"]["retry_at"] = min(core.now() + self.watch["limit_retry_seconds"],
                                              (st.get("limit") or {}).get("until") or float("inf"))
                core.event(st, "handoff failed")
            return
        self.judge(run_id)
        action, reason = self.conclude(run_id, None, provider)
        if action == "stall":
            self.stall(run_id, reason)

    def judge(self, run_id):
        """The other provider has no hook, so checks and review are started here."""
        with core.edit(run_id) as st:
            st["runner"] = dict(core.identify(os.getpid()) or {}, kind="watcher")
        try:
            record = agents.review(run_id, self.config, lambda text: self.log("%s: %s" % (run_id, text)))
            self.log("%s: review by %s: %s" % (run_id, record["provider"], record["verdict"]))
        except core.CeoError as exc:
            self.log("%s: %s" % (run_id, exc))

    def stall(self, run_id, why):
        with core.edit(run_id) as st:
            if st["status"] == "active":
                core.stall(st, why)
        self.log("%s: STALLED, not finished: %s" % (run_id, why))

    # Passes over all runs.
    def candidates(self, only=None):
        for run_id in [only] if only else core.list_runs():
            try:
                st = core.load(run_id)
            except core.CeoError as exc:
                self.log("%s: skipped: %s" % (run_id, exc))
                continue
            if st["status"] == "active":
                yield run_id, st

    def once(self, only=None, dry_run=False):
        jobs = []
        gate = threading.Semaphore(max(1, int(self.watch["max_parallel"])))
        for run_id, st in self.candidates(only):
            if dry_run:
                self.log("%s: %s (%s)" % ((run_id,) + self.decide(st)))
                continue
            jobs.append(self.launch(run_id, gate))
        for job in jobs:
            job.join()

    def launch(self, run_id, gate):
        def work():
            with gate:
                try:
                    action, why = self.supervise(run_id)
                    if action == "skip":
                        self.log("%s: nothing to do (%s)" % (run_id, why))
                except Exception as exc:  # one broken run must not stop the others
                    self.log("%s: internal problem: %s: %s" % (run_id, type(exc).__name__, exc))
        thread = threading.Thread(target=work, daemon=True)
        thread.start()
        return thread

    def forever(self, only=None):
        gate = threading.Semaphore(max(1, int(self.watch["max_parallel"])))
        jobs = {}
        while True:
            jobs = {k: t for k, t in jobs.items() if t.is_alive()}
            for run_id, st in self.candidates(only):
                if run_id not in jobs and self.decide(st)[0] != "skip":
                    jobs[run_id] = self.launch(run_id, gate)
            time.sleep(self.watch["interval_seconds"])


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--once", action="store_true", help="one pass, then exit")
    ap.add_argument("--dry-run", action="store_true", help="only show decisions")
    ap.add_argument("--run", help="watch only this run")
    args = ap.parse_args(argv)
    if os.name == "nt":
        print("ceo_watch: Windows is not supported, because a session's process cannot be identified safely there.",
              file=sys.stderr)
        return 2
    try:
        config = core.load_config(strict=True)
        if config["watch"]["on_limit"] not in ("wait", "handoff"):
            raise core.CeoError("watch.on_limit must be 'wait' or 'handoff'")
        watcher = Watcher(config, lambda text: print("%s %s" % (core.stamp(), text), flush=True))
        if args.once or args.dry_run:
            watcher.once(args.run, args.dry_run)
        else:
            watcher.forever(args.run)
    except core.CeoError as exc:
        print("ceo_watch: %s" % exc, file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())

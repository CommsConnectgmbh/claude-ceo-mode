#!/usr/bin/env python3
"""ceo.py: keep one task honest from start to evidence. See SKILL.md for the workflow."""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ceo_agents as agents  # noqa: E402
import ceo_core as core  # noqa: E402

TRIVIAL = {"", ":", "true", "/bin/true", "/usr/bin/true", "exit", "exit 0"}


def in_claude():
    return bool(os.environ.get("CLAUDECODE") or os.environ.get("CLAUDE_CODE_CHILD_SESSION"))


def session_of(args):
    return own_session(args, args.session or os.environ.get("CLAUDE_CODE_SESSION_ID") or "")


def own_session(args, session):
    """A forked session still has the old session id in its conversation. Only the original may write."""
    own = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if in_claude() and own and session and session != own and args.command not in ("status", "brief"):
        raise core.CeoError("this run belongs to another session (%s, this one is %s). A fork does not take the run along; "
                            "the user can start a new one with /ceo" % (session, own))
    return session


def run_of(args):
    if args.run:
        own_session(args, core.load(args.run)["session"])
        return args.run
    run_id = core.run_for_session(session_of(args))
    if not run_id:
        raise core.CeoError("no CEO run for this session; pass --run ID (see 'status --all')")
    return run_id


def require(st, *states):
    if st["status"] not in states:
        raise core.CeoError("run %s is %s; this needs: %s" % (st["id"], st["status"], ", ".join(states)))


def check_text(command):
    if command.strip().rstrip(";").strip() in TRIVIAL:
        raise core.CeoError("a check must be able to fail; %r proves nothing" % command)
    return command


def directory(path):
    if path is None:
        return None
    path = os.path.realpath(path)
    if not os.path.isdir(path):
        raise core.CeoError("directory does not exist: " + path)
    return path


# --- commands --------------------------------------------------------------

def cmd_start(args):
    if args.task_file:
        with open(args.task_file, encoding="utf-8") as fh:
            task = fh.read()
    elif args.task == ["-"]:
        task = sys.stdin.read()
    else:
        task = " ".join(args.task)
    owner = core.identify(args.pid) if args.pid else core.claude_owner()
    st, created = core.create_run(task, session_of(args), args.cwd or os.getcwd(), args.plan, args.no_handoff, owner)
    if not created:
        print("This session already has an active run; keeping it.")
    print("run %s, status %s, cwd %s" % (st["id"], st["status"], st["cwd"]))


def cmd_begin(args):
    with core.edit(run_of(args)) as st:
        require(st, "planning")
        st["status"] = "active"
        core.event(st, "planning finished")
    print("Planning is over. From here on, decide yourself and record it with 'decide'.")


def cmd_gate_add(args):
    if args.manual:
        if args.check or not (args.reason or "").strip():
            raise core.CeoError("a manual gate has no --check and needs --reason: why can no command verify this?")
    elif args.check is None:
        raise core.CeoError("a gate needs --check COMMAND (or --manual --reason TEXT)")
    else:
        check_text(args.check)
    if not args.outcome.strip():
        raise core.CeoError("the outcome is empty")
    with core.edit(run_of(args)) as st:
        require(st, "planning", "active", "stalled")
        gate = {"id": "g%d" % st["next_gate"], "kind": "manual" if args.manual else "check",
                "outcome": args.outcome.strip(), "check": args.check, "cwd": directory(args.cwd),
                "timeout": args.timeout, "reason": args.reason, "evidence": None}
        st["next_gate"] += 1
        st["gates"].append(gate)
        core.event(st, "gate added", gate=gate["id"])
    print("%s added" % gate["id"])


def cmd_gate_change(args):
    if args.outcome is None and args.check is None and args.timeout is None:
        raise core.CeoError("nothing to change: pass --outcome, --check or --timeout")
    with core.edit(run_of(args)) as st:
        require(st, "planning", "active", "stalled")
        gate = core.find_gate(st, args.gate)
        if args.check is not None and gate["kind"] == "manual":
            raise core.CeoError("%s is manual; add a new gate with a check instead" % args.gate)
        gate.setdefault("history", []).append({"at": core.stamp(), "before": core.gate_def(gate), "why": args.reason})
        for name in ("outcome", "check", "timeout"):
            value = getattr(args, name)
            if value is not None:
                gate[name] = check_text(value) if name == "check" else value
        core.event(st, "gate changed", gate=gate["id"], why=args.reason)
    print("%s changed; the old version stays visible to the reviewer. Run its check again." % args.gate)


def cmd_gate_remove(args):
    with core.edit(run_of(args)) as st:
        require(st, "planning", "active", "stalled")
        gate = core.find_gate(st, args.gate)
        gate["removed"] = {"at": core.stamp(), "reason": args.reason}
        core.event(st, "gate removed", gate=gate["id"], why=args.reason)
    print("%s removed; it stays visible to the reviewer." % args.gate)


def cmd_check(args):
    run_id = run_of(args)
    st = core.load(run_id)
    require(st, "planning", "active", "stalled")
    config, key = core.load_config(), core.signing_key()
    ids = args.gates or [g["id"] for g in st["gates"]
                         if g["kind"] == "check" and not g.get("removed") and not g.get("blocked")]
    if not ids:
        raise core.CeoError("no gates with a check yet")
    failed = 0
    for gate_id in ids:
        evidence = core.run_check(run_id, gate_id, key, config)
        ok = evidence["exit"] == 0
        failed += not ok
        print("%s %s (exit %s, %s s)" % ("PASS" if ok else "FAIL", gate_id, evidence["exit"], evidence["seconds"]))
        if not ok:
            print((evidence["note"] or "") + "\n" + evidence["tail"].strip())
    return 1 if failed else 0


def cmd_block(args):
    with core.edit(run_of(args)) as st:
        require(st, "active", "stalled")
        core.block(st, args.gate, args.reason, args.needs, core.signing_key())
    print("%s blocked; it will be listed as unfinished in the final report." % args.gate)


def cmd_unblock(args):
    with core.claim(run_of(args)) as st:
        require(st, "active", "stalled", "blocked")
        gate = core.find_gate(st, args.gate)
        if not gate.get("blocked"):
            raise core.CeoError("%s is not blocked" % args.gate)
        gate.setdefault("history", []).append({"at": core.stamp(), "unblocked": gate.pop("blocked")})
        if st["status"] == "blocked":
            core.reactivate(st)
        core.event(st, "gate unblocked", gate=gate["id"])
    print("%s is open again." % args.gate)


def cmd_decide(args):
    with core.edit(run_of(args)) as st:
        require(st, "planning", "active", "stalled")
        st["decisions"].append({"at": core.stamp(), "by": "claude", "what": args.what, "why": args.why})
    print("decision %d recorded" % len(st["decisions"]))


def cmd_review(args):
    record = agents.review(run_of(args), core.load_config(strict=True), lambda text: print(text, flush=True))
    print("%s by %s%s" % (record["verdict"].upper(), record["provider"],
                          "" if record["independent"] else " (NOT INDEPENDENT: it also worked on this run)"))
    for finding in record["findings"]:
        print("- " + core.finding_text(finding))
    if record["manual_confirmed"]:
        print("manually confirmed: " + ", ".join(record["manual_confirmed"]))
    return 0 if record["verdict"] == "approve" else 1


def cmd_status(args):
    if args.all:
        for run_id in core.list_runs():
            try:
                st = core.load(run_id)
                print("%s  %-8s  %s" % (run_id, st["status"], core.shorten(st["task"], 80)))
            except core.CeoError as exc:
                print("%s  unreadable: %s" % (run_id, exc))
        return 0
    st, key = core.load(run_of(args)), core.signing_key()
    if args.json:
        ev = core.evaluate(st, key)
        print(json.dumps({"id": st["id"], "status": st["status"], "session": st["session"], "cwd": st["cwd"],
                          "gates": dict(ev["states"]), "approved": ev["approved"], "complete": ev["complete"],
                          "decisions": len(st["decisions"]), "reviews": len(st["reviews"]),
                          "blocks": st["progress"]["total"], "watch": st["watch"], "limit": st["limit"]}, indent=1))
    else:
        print(core.report(st, key))
    return 0


def cmd_finish(args):
    run_id, key = run_of(args), core.signing_key()
    st = core.load(run_id)
    if st["status"] in ("active", "stalled"):
        work = core.work_state(st)
        with core.edit(run_id) as st:
            core.settle(st, key, work)
    print(core.report(st, key))
    if st["status"] in ("done", "blocked"):
        return 0 if st["status"] == "done" else 3
    ev = core.evaluate(st, key)
    missing = list(ev["unfinished"])
    if not ev["states"]:
        missing.append("gates (none defined)")
    if not ev["approved"]:
        missing.append("a valid approving review")
    elif ev["stale"] or ev["work"]["problem"]:
        missing.append("checks and review on the present state of the files")
    print("\nNot finished. Missing: " + ", ".join(missing))
    return 1


def cmd_stop(args):
    if in_claude():
        raise core.CeoError("only the user can stop a run: type '/ceo stop' in the session, or run this command "
                            "in your own terminal with --run ID")
    stop_run(run_of(args), args.reason)
    print("Stopped. The run is recorded as not finished.")


def stop_run(run_id, reason=None):
    with core.claim(run_id) as st:
        if st["status"] in ("done", "stopped"):
            raise core.CeoError("run is already " + st["status"])
        st["status"], st["ended_at"], st["waiting"] = "stopped", core.now(), None
        core.event(st, "stopped by the user", why=reason)


def cmd_resume(args):
    if in_claude():
        raise core.CeoError("only the user can restart a run: type '/ceo resume' in the session, or run this "
                            "command in your own terminal with --run ID")
    resume_run(run_of(args))
    print("Active again.")


def resume_run(run_id):
    with core.claim(run_id) as st:
        require(st, "stalled", "stopped", "blocked")
        core.reactivate(st)
        st["progress"].update(blocks=0, total=0)
        st["watch"].update(no_progress=0, total=0, retry_at=0, limit_hits=0)
        core.event(st, "resumed by the user")


def cmd_no_handoff(args):
    with core.edit(run_of(args)) as st:
        st["no_handoff"] = True
        core.event(st, "claude only")
    print("This run now stays with Claude. That cannot be undone for this run. A provider that is already at work keeps "
          "what it was given.")


def cmd_brief(args):
    st = core.load(run_of(args))
    print(agents.brief(st, core.evaluate(st, core.signing_key())))


def parser():
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--run", help="run id (default: the run of the current Claude session)")
    common.add_argument("--session", help="Claude session id (default: $CLAUDE_CODE_SESSION_ID)")
    top = argparse.ArgumentParser(prog="ceo.py", description=__doc__)
    sub = top.add_subparsers(dest="command", required=True)

    def add(parent, name, func, text):
        p = parent.add_parser(name, help=text, description=text, parents=[common])
        p.set_defaults(func=func)
        return p

    p = add(sub, "start", cmd_start, "create a run for this session")
    p.add_argument("task", nargs="*", help="the task, or - for stdin")
    p.add_argument("--task-file")
    p.add_argument("--plan", action="store_true", help="begin with a planning phase in which questions are allowed")
    p.add_argument("--no-handoff", "--claude-only", action="store_true", dest="no_handoff",
                   help="never send this run to another provider, not even for review")
    p.add_argument("--cwd")
    p.add_argument("--pid", type=int, help="process that owns the session (default: $CLAUDE_PID)")
    add(sub, "begin", cmd_begin, "end the planning phase")

    gate = sub.add_parser("gate", help="add, change or remove gates").add_subparsers(dest="action", required=True)
    p = add(gate, "add", cmd_gate_add, "add an outcome and the command that proves it")
    p.add_argument("--outcome", required=True)
    p.add_argument("--check", help="shell command; exit 0 means the outcome is reached")
    p.add_argument("--manual", action="store_true", help="no command can verify it; the reviewer has to confirm it")
    p.add_argument("--reason")
    p.add_argument("--cwd")
    p.add_argument("--timeout", type=int)
    p = add(gate, "change", cmd_gate_change, "change a gate; the old version stays on record")
    p.add_argument("gate")
    p.add_argument("--outcome")
    p.add_argument("--check")
    p.add_argument("--timeout", type=int)
    p.add_argument("--reason", required=True)
    p = add(gate, "remove", cmd_gate_remove, "remove a gate; it stays on record")
    p.add_argument("gate")
    p.add_argument("--reason", required=True)

    p = add(sub, "check", cmd_check, "run gate checks and record the results")
    p.add_argument("gates", nargs="*")
    p = add(sub, "block", cmd_block, "mark a gate as impossible without the user")
    p.add_argument("gate")
    p.add_argument("--reason", required=True)
    p.add_argument("--needs", required=True, help="what exactly the user has to provide")
    p = add(sub, "unblock", cmd_unblock, "reopen a blocked gate")
    p.add_argument("gate")
    p = add(sub, "decide", cmd_decide, "record a decision taken without asking")
    p.add_argument("what")
    p.add_argument("--why", required=True)
    add(sub, "review", cmd_review, "re-run all checks and have another model judge the work")
    p = add(sub, "status", cmd_status, "show the run")
    p.add_argument("--json", action="store_true")
    p.add_argument("--all", action="store_true", help="list all runs")
    add(sub, "finish", cmd_finish, "end the run if the evidence allows it, and print the report")
    p = add(sub, "stop", cmd_stop, "stop the run (user only)")
    p.add_argument("--reason")
    add(sub, "resume", cmd_resume, "reactivate a stalled, stopped or blocked run (user only)")
    add(sub, "no-handoff", cmd_no_handoff, "keep this run with Claude only")
    add(sub, "brief", cmd_brief, "print the handoff brief")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return args.func(args) or 0
    except core.CeoError as exc:
        print("ceo: %s" % exc, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

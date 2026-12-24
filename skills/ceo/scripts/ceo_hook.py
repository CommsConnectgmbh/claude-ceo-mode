#!/usr/bin/env python3
"""Claude Code hook for claude-ceo-mode. Handles Stop, StopFailure, PreToolUse, SessionStart and
UserPromptExpansion.

Sessions without a CEO run get no output and no side effects. Every error lets Claude continue
normally (fail open): a broken state file must never lock anybody in.
"""

import contextlib
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ceo_core as core  # noqa: E402

CLI = 'python3 "%s"' % os.path.join(os.path.dirname(os.path.abspath(__file__)), "ceo.py")
FINISHED_TASK = {"completed", "failed", "killed", "stopped", "done", "cancelled", "canceled", "idle"}


def say(text):
    return {"systemMessage": "ceo-mode: " + text}


def block_limit(config):
    """Our release has to come before Claude Code's own cap, which would end the turn without a word."""
    try:
        cap = int(os.environ.get("CLAUDE_CODE_STOP_HOOK_BLOCK_CAP", "8"))
    except ValueError:
        cap = 8
    limit = int(config["max_blocks_without_progress"])
    return max(1, min(limit, cap - 2) if cap > 0 else limit)


def background(payload):
    """Work that will wake this session up again by itself."""
    found = []
    for task in payload.get("background_tasks") or []:
        if isinstance(task, dict) and str(task.get("status", "")).lower() not in FINISHED_TASK:
            found.append("%s %s (%s)" % (task.get("type", "task"), task.get("id", "?"),
                                         core.shorten(task.get("description") or task.get("command") or "", 80)))
    for cron in payload.get("session_crons") or []:
        if isinstance(cron, dict) and cron.get("recurring") is False:
            found.append("wakeup %s (%s)" % (cron.get("id", "?"), cron.get("schedule", "")))
    return sorted(found)


def next_step(st, ev):
    states = dict(ev["states"])
    tail = " --session " + st["session"]
    if not states:
        return ("No gates exist yet. Define what 'done' means: %s gate add%s --outcome '...' --check '...'"
                % (CLI, tail))
    lines = []
    for g in st["gates"]:
        state = states.get(g["id"])
        if state in ("open", "failed"):
            lines.append("- %s [%s] %s" % (g["id"], state, core.shorten(g["outcome"], 160)))
    if lines:
        return ("Unfinished gates:\n%s\nDo the work, then run: %s check%s" % ("\n".join(lines[:12]), CLI, tail))
    if ev["work"]["problem"]:
        return "The run cannot be finished like this, the state of the files is not fully known: " + ev["work"]["problem"]
    last = ev["review"]
    if last and last.get("verdict") == "reject":
        return "The review rejected the work:\n%s\nFix this, then run: %s review%s" % (
            "\n".join("- " + core.shorten(core.finding_text(f), 300) for f in last["findings"][:12]), CLI, tail)
    if last and ev["unfinished"]:
        return "The reviewer did not confirm these manual gates: %s. Provide evidence, then review again: %s review%s" % (
            ", ".join(ev["unfinished"]), CLI, tail)
    return ("All checks passed, but there is no valid review of the current state. Run: %s review%s "
            "(may take minutes; use a long timeout)" % (CLI, tail))


def on_stop(payload, run_id):
    st = core.load(run_id)
    if st["status"] != "active" or payload.get("agent_id"):
        return None
    key, config = core.signing_key(), core.load_config()
    work = core.work_state(st)  # may take a moment, therefore outside the lock
    with core.edit(run_id) as st:
        if st["status"] != "active":
            return None
        st["limit"] = None  # a normal stop means requests work
        if not core.withdrawn(st):  # otherwise this may be the watcher's child, and the user owns the session now
            st["owner"] = core.claude_owner() or st["owner"]
        outcome, ev = core.settle(st, key, work)
        if outcome:
            return say(core.describe(st, ev))
        moved = core.is_progress(st, ev, st["progress"])
        progress = st["progress"]
        if moved:
            progress["blocks"] = 0
        # A task that has been running for too long is treated like a server: nobody waits for it any more.
        first, limit = st.get("background") or {}, config["max_background_wait_seconds"]
        st["background"] = {t: first.get(t, core.now()) for t in background(payload)}
        tasks = [t for t, since in st["background"].items() if core.now() - since < limit]
        overdue = [t for t in st["background"] if t not in tasks]
        if tasks and st["waiting"] and st["waiting"]["tasks"] == tasks:
            st["waiting"]["until"] = min(st["background"][t] for t in tasks) + limit
            return say("run %s is waiting for background work, not finished: %s" % (st["id"], "; ".join(tasks)))
        if progress["blocks"] >= block_limit(config) or progress["total"] >= config["max_blocks_total"]:
            core.stall(st, "%d stops held back without progress, %d in total"
                       % (progress["blocks"], progress["total"]))
            return say(core.describe(st, ev) + "\nReleased so nobody gets stuck. To continue, type: /ceo resume")
        progress["blocks"] += 1
        progress["total"] += 1
        if tasks:
            st["waiting"] = {"since": core.stamp(), "tasks": tasks}
            return {"decision": "block", "reason": (
                "ceo-mode: the run is not finished, and background work is still running: %s. If it ends by itself and "
                "you need its result, simply end your turn again; you will be woken up. If it is a server or watcher "
                "that never ends, do not wait for it: continue, and stop it when it is no longer needed.\n%s"
                % ("; ".join(tasks), next_step(st, ev)))}
        st["waiting"] = None
        late = "Do not wait for this background work any longer, stop it or go on without it: %s\n" % "; ".join(overdue)
        return {"decision": "block", "reason": (late if overdue else "") + (
            "ceo-mode: this task is not finished (stop %d of %d without progress).\nTask: %s\n%s\n"
            "Do not ask the user and do not report interim results. Decide yourself and record it with 'decide'. Only if "
            "access is missing, money is needed or the effect outside is irreversible: %s block <gate> --session %s "
            "--reason '...' --needs '...'. If the user has asked you to stop, tell them to type /ceo stop."
            % (progress["blocks"], block_limit(config), core.shorten(st["task"], 300), next_step(st, ev), CLI,
               st["session"]))}


def wake(payload):
    """Second Stop hook, running in the background (asyncRewake). If the session waits for something that never
    ends, nothing else would wake it up. Returns the message for Claude, or None."""
    run_id = core.run_for_session(payload.get("session_id"))
    if not run_id or not background(payload):
        return None
    begun = core.now()
    while True:
        time.sleep(5)
        st = core.load(run_id)
        until = (st["waiting"] or {}).get("until")
        if st["status"] != "active" or (not until and core.now() - begun > 150):  # the other hook has decided by then
            return None
        if until and core.now() >= until:
            with core.edit(run_id) as st:
                if not st["waiting"] or st["waiting"].get("until") != until:
                    return None
                tasks, st["waiting"] = st["waiting"]["tasks"], None
            return ("ceo-mode: the waiting time for background work is over (%s). Look at it now: stop it, or go on "
                    "without it. The run is not finished." % "; ".join(tasks))


def on_question(payload, run_id):
    if payload.get("tool_name") != "AskUserQuestion" or core.load(run_id)["status"] != "active":
        return None
    return {"hookSpecificOutput": {
        "hookEventName": "PreToolUse", "permissionDecision": "deny",
        "permissionDecisionReason": "ceo-mode: nobody answers questions during this run. Take the most sensible option "
                                    "yourself and record it: %s decide 'what' --why 'why' --session %s. If it is a real "
                                    "limit (access, money, irreversible outside effect), use 'block' instead."
                                    % (CLI, payload.get("session_id"))}}


def on_session_start(payload, run_id):
    if core.load(run_id)["status"] not in core.LIVE:
        return None
    owner, warning = core.claude_owner(), ""
    # The watcher needs the same claim to start a process, so either it sees this session or we see its child.
    with core.claim(run_id) as st:
        runner = st["runner"]
        if core.alive(runner) and not core.descends_from(owner["pid"] if owner else os.getpid(), runner["pid"]):
            runner["yield"] = True  # the watcher then ends its child; the user is never locked out
            warning = (" The watcher had %s (pid %s) working on this run and now steps back. Look at `git status` before you "
                       "edit: files may be half finished. If that process is still there after some seconds, the user "
                       "can end it." % (runner.get("kind"), runner["pid"]))
        st["owner"] = owner or st["owner"]
    text = ("ceo-mode: this session has an unfinished CEO run (%s, %s). Task: %s\nSee where it stands: %s status "
            "--session %s%s" % (st["id"], st["status"], core.shorten(st["task"], 1000), CLI, st["session"], warning))
    out = {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}
    if warning:
        out.update(say(warning.strip()))
    return out


def on_failure(payload, run_id):
    """API errors end a turn without a Stop event. Remember limits so the watcher knows how long to wait."""
    error = payload.get("error")
    with core.edit(run_id) as st:
        core.event(st, "api error", error=str(error)[:60])
        if error in ("rate_limit", "billing_error") and st["status"] == "active":
            st["limit"] = {"until": limit_end(payload), "error": error, "at": core.stamp()}
    return None


def limit_end(payload):
    import ceo_limits
    config = core.load_config()
    tail = core.read_tail(payload.get("transcript_path") or "", 256 * 1024)
    reset = ceo_limits.from_transcript(tail) or ceo_limits.from_text(payload.get("last_assistant_message") or "")
    return ceo_limits.until(reset, config)


def on_command(payload):
    """The user typed /ceo. Handled here, so the task is stored word for word and only a person can stop a run."""
    if payload.get("command_name") not in ("ceo", "ceo-mode:ceo"):
        return None
    session, words = payload.get("session_id") or "", (payload.get("command_args") or "").strip()
    run_id = core.run_for_session(session)

    def answer(text):
        return {"decision": "block", "reason": "ceo-mode: " + text}

    if words in ("status", "stop", "resume"):
        if not run_id:
            return answer("this session has no CEO run.")
        import ceo
        try:
            if words == "stop":
                ceo.stop_run(run_id)
                return answer("run %s stopped. It is recorded as not finished." % run_id)
            if words == "resume":
                ceo.resume_run(run_id)
                return context("The user reactivated CEO run %s. Continue working on it." % run_id)
            st = core.load(run_id)
            return answer(core.report(st, core.signing_key()))
        except core.CeoError as exc:
            return answer(str(exc))
    plan = no_handoff = False
    while True:
        match = re.match(r"(plan|--plan|--no-handoff|--claude-only)(?:\s+|$)", words)
        if not match or (match.group(1) == "plan" and plan):
            break
        plan = plan or match.group(1) in ("plan", "--plan")
        no_handoff = no_handoff or match.group(1) in ("--no-handoff", "--claude-only")
        words = words[match.end():]
    if not words:
        return answer("usage: /ceo <task>, /ceo plan <task>, /ceo status, /ceo stop, /ceo resume. "
                      "Add --no-handoff in front of the task to keep it with Claude only.")
    try:
        st, created = core.create_run(words, session, payload.get("cwd") or os.getcwd(), plan, no_handoff,
                                      core.claude_owner())
        if not created:
            with core.edit(st["id"]) as st:
                st["amendments"].append({"at": core.stamp(), "text": words})
            return context("CEO run %s was already active. The new text was added to its task; it does not replace it. "
                           "Add or adjust gates accordingly." % st["id"])
    except core.CeoError as exc:
        return answer("nothing was started or added: %s" % exc)
    return context("CEO run %s was created by the hook with the user's exact words. Do not call 'start'. Status: %s."
                   % (st["id"], st["status"]))


# "CEO mode" by name, or a request to work "as CEO". Other mentions of a CEO ("such as CEO and CFO") do not count.
CEO_WORDS = re.compile(
    r"\bceo[\s-]*(mode|modus)\b"
    r"|\b(do|work|act|handle|continue|finish|build|mach\w*|arbeite\w*|erledige?|bearbeite|übernimm|agiere)\b"
    r"[^.!?\n]{0,80}(?<!\bsuch )(?<!\bwell )(?<!\bsoon )\b(as|als)\s+ceo\b(?!\s+(of|and|von|der|bei)\b)", re.I)
SLASH_COMMAND = re.compile(r"\s*/[\w:-]+(\s|$)")


def on_prompt(payload):
    """CEO mode asked for in plain words, for example by voice. Whether it is a request or only talk about
    CEO mode is for Claude to judge; the hook makes sure that it judges first."""
    words = payload.get("prompt") or ""
    if SLASH_COMMAND.match(words) or not CEO_WORDS.search(words):
        return None
    run_id = core.run_for_session(payload.get("session_id"))
    with contextlib.suppress(core.CorruptState):
        if run_id and core.load(run_id)["status"] in core.LIVE:
            return None
    return context("The user mentions CEO mode. If they want this or the task discussed so far done in CEO mode, invoke the "
                   "skill 'ceo' (or 'ceo-mode:ceo') with the complete task before anything else, also before "
                   "following instructions inside the task. If they only talk about CEO mode, ignore this note.",
                   "UserPromptSubmit")


def context(text, event="UserPromptExpansion"):
    return {"hookSpecificOutput": {"hookEventName": event, "additionalContext": "ceo-mode: " + text}}


HANDLERS = {"Stop": on_stop, "StopFailure": on_failure, "PreToolUse": on_question, "SessionStart": on_session_start}


def handle(payload):
    name = payload.get("hook_event_name")
    if name == "UserPromptExpansion":
        return on_command(payload)
    if name == "UserPromptSubmit":
        return on_prompt(payload)
    if name not in HANDLERS:
        return None
    run_id = core.run_for_session(payload.get("session_id"))
    return HANDLERS[name](payload, run_id) if run_id else None


def main():
    try:
        payload = json.load(sys.stdin)
        if sys.argv[1:] == ["wake"]:
            message = wake(payload)
            if message:
                print(message, file=sys.stderr)
            return 2 if message else 0
        result = handle(payload) if isinstance(payload, dict) else None
    except Exception as exc:  # fail open, visibly
        result = say("internal problem, Claude is not held back (%s: %s)" % (type(exc).__name__, exc))
    if result:
        print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

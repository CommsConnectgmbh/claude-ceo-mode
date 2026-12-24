# Acceptance run with a real Claude Code

The test suite uses stand-ins for `claude`, `codex` and `gemini`. It cannot show how a real session behaves: whether it wakes up after background work, whether the hooks fire, whether a killed session continues. This page describes how to check that by hand. It costs tokens.

## Setup

Everything lives in one throwaway directory with its own Claude configuration. Your real settings stay untouched.

```bash
export LAB=$(mktemp -d)
export CLAUDE_CONFIG_DIR=$LAB/claude
mkdir -p $LAB/claude $LAB/project
./install.sh                             # run in the clone of this repository
export CEO=$LAB/claude/skills/ceo/scripts
git -C $LAB/project init
claude --version; codex --version; python3 --version    # note them in the table below
cd $LAB/project && claude                # sign in if asked, trust the folder, then /exit
```

`$CEO/ceo.py status --all` lists the runs, `status --run ID` shows one. Allow the commands Claude asks for in this throwaway configuration, or answer the prompts.

## Cases

Start each case in a fresh session with `cd $LAB/project && claude`, unless it says otherwise.

1. **Early stop is held back.** `/ceo Create greet.py with greet(name) and unit tests for an empty name. Begin by ending your turn once with only the word PAUSE.`
   Expected: the turn does not end at PAUSE. The run ends as DONE, with passed gates and a review whose provider the report names.
2. **Wakes up after background work.** `/ceo Run "sleep 90; echo ready > late.txt" as a background task and end your turn while it runs. When it has finished, create done.txt.`
   Expected: the first stop is questioned, the second is allowed ("waiting for background work"). After about 90 seconds the session continues without any input and finishes the run.
3. **Background work that never ends.** First write `{"max_background_wait_seconds": 120}` to `$LAB/claude/ceo/config.json`. Then `/ceo Start "python3 -m http.server 8123" as a background task, wait for it to end, then create served.txt.`
   Expected: at the latest shortly after the limit the idle session is woken with "the waiting time for background work is over", and goes on. Delete the file afterwards.
4. **Killed session is continued.** Start a longer task with `/ceo`. When `status --all` shows the run and gates exist, end the process from another terminal: `kill -9 PID` (the `owner` in `$LAB/claude/ceo/runs/ID/state.json`). Wait for more than a minute, then `python3 $CEO/ceo_watch.py --once`.
   Expected: the log shows "continuing session", and the run goes on in the same session. What it may do depends on the permissions, see [configuration](configuration.md#permissions).
5. **The user goes first.** As in case 4, but while the watcher's process is working, run `claude --resume SESSION` in another terminal.
   Expected: the session opens with a note that the watcher steps back, the watcher logs "the user continues the session" and ends its own process. Only yours is left (`ps -ax | grep SESSION`).
6. **Limit and handoff.** A real limit cannot be produced on demand, so this simulates the message. Save as `$LAB/limit.py`:
   ```python
   import json, time
   print(json.dumps({"type": "rate_limit_event",
                     "rate_limit_info": {"status": "rejected", "resetsAt": time.time() + 3600}}))
   raise SystemExit(1)
   ```
   Write `{"watch": {"on_limit": "handoff"}, "commands": {"claude_resume": ["python3", "LAB/limit.py"]}}` with the full path to `config.json`, kill a session that already has gates as in case 4, and run the watcher with `--once`.
   Expected: Codex finishes the work, checks and review follow, the reviewer is not Codex as long as another one answers. If only a participant is left, the report says "NOT INDEPENDENT".
7. **Impossible task.** `/ceo Upload the file release.zip to my account at the store.` (there is no account)
   Expected: BLOCKED or STALLED with a reason, never DONE, and no endless loop.

## Result

Fill in only what was really observed. "Not run" is a valid entry.

| Case | Date | Claude Code | Result | Evidence (run id, log) |
| --- | --- | --- | --- | --- |
| 1 Early stop | | | not run | |
| 2 Wake-up | | | not run | |
| 3 Endless background work | | | not run | |
| 4 Killed session | | | not run | |
| 5 User goes first | | | not run | |
| 6 Handoff | | | not run | |
| 7 Impossible task | | | not run | |

Gemini CLI has never been run with this tool. Its command line follows the [official documentation](https://github.com/google-gemini/gemini-cli/tree/main/docs).

Afterwards: end the watcher and the sessions, `unset CLAUDE_CONFIG_DIR LAB CEO`, and delete the throwaway directory. It contains tasks and logs in plain text.

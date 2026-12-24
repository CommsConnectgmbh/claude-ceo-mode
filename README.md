[Deutsch](README.de.md)

# claude-ceo-mode

**Hand Claude Code a task. It works until evidence shows the task is finished, or tells you exactly what is missing.**

Long tasks in Claude Code often end early: with a question, an interim report, "tests are still running", a crash or a usage limit. `/ceo` changes who decides that the work is over. Claude no longer does. Commands and a second model do.

- **Gates:** every promised outcome gets a command. It counts only if this tool ran it and it exited 0.
- **Independent review:** another model checks task, gates, diff and decisions. Any later change voids its verdict, and all checks must have passed on exactly the files it saw.
- **Stop hook:** holds the session open while something is missing, and lets go visibly when nothing moves anymore.
- **Watcher (optional):** continues runs after a crash, waits for usage limits to reset, or hands over to Codex or Gemini.

Python standard library only, 3.9 or newer. MIT.

## Installation

Requirements: Claude Code, `python3`, macOS or Linux. For reviews by another model: a signed-in [Codex CLI](https://github.com/openai/codex) or [Gemini CLI](https://github.com/google-gemini/gemini-cli). Without them a fresh Claude process reviews.

```bash
git clone https://github.com/CommsConnectgmbh/claude-ceo-mode
cd claude-ceo-mode
./install.sh
```

Or as a plugin; the full command is then `/ceo-mode:ceo`, and `/ceo` works as long as no other skill has that name:

```text
/plugin marketplace add CommsConnectgmbh/claude-ceo-mode
/plugin install ceo-mode@claude-ceo-mode
```

Use one of the two, otherwise every hook runs twice. `./uninstall.sh` removes everything except your run records and the settings backup. Your other hooks stay as they are.

> **Privacy:** by default the review sends the task, diff and check output to Codex or Gemini. For confidential work use `/ceo --no-handoff <task>`, or set `"no_handoff": true` in the [configuration](docs/configuration.md). Then only Claude sees it.

## Usage

| Command | Effect |
| --- | --- |
| `/ceo <task>` | Claude starts, decides open points itself and records why |
| `/ceo plan <task>` | Claude asks all questions once at the beginning, then works without asking |
| `/ceo status` | Gates, review, decisions |
| `/ceo stop` | End the run. Only you can do this, not Claude |
| `/ceo resume` | Reactivate a stalled, stopped or blocked run |

Typing `/ceo <more>` during a run adds to its task. Esc interrupts Claude as usual, but the run stays active. Asking Claude in plain words to stop does not end it either; `/ceo stop` does.

A run ends in one of four ways, and only the first is called finished:

- **done:** all gates passed, valid approving review
- **blocked:** everything else passed, the rest needs you (access, money, an irreversible effect). The report says what exactly. If a review considers the block solvable, the work goes on
- **stalled:** no progress over several attempts
- **stopped:** by you

## How it works

1. Typing `/ceo` stores your exact words in `~/.claude/ceo`, outside of the project, bound to this session.
2. Claude defines gates, for example `--outcome "import handles empty files" --check "pytest tests/test_import.py -k empty"`.
3. When Claude wants to stop, the hook looks at the gates. If something is missing, Claude gets the list and continues.
4. `ceo.py review` runs all checks again, twice if one of them writes files, and asks the reviewer. Checks that change files on every run have no common state and are named. The verdict is bound to a hash of task, gates, decisions and git state.
5. Removed or changed gates, manual gates and every decision are shown to the reviewer.

**Background work:** if Claude stops while a background task is running, the hook asks once whether it is worth waiting for. If Claude ends its turn again, the session may wait, because Claude Code wakes it up when the task ends. After one hour (`max_background_wait_seconds`) the hook wakes it up instead, so a server that never ends does not leave the run lying around.

**Watcher:** see [docs/watcher.md](docs/watcher.md). It is never started without you.

## What it cannot do

- **Get around permissions.** What Claude does itself stays under your prompts, deny rules, hooks and git protection. In an unattended session, whatever your settings do not allow is denied.
- **Apply your permission rules to checks.** `ceo.py check`, `ceo.py review` and the watcher run the stored check commands directly, with your user rights and without a sandbox. If you allow `check` or `review` in general, you allow these commands and the project code they call. See [permissions](docs/configuration.md#permissions).
- **Judge taste.** Whether a text or design is good is not a command. Manual gates only make sure that a reviewer looked.
- **Repair an unclear goal.** "Make it better" leads to gates that measure something else. Use `/ceo plan`.
- **Guarantee correctness.** Gates are written by the model that does the work, and reviewers make mistakes.
- **See everything as progress.** Changes outside of the working directory are only visible through gates. Files ignored by git and folders like `node_modules` or `.venv` are not part of the fingerprint. A folder that cannot be captured completely (unreadable, or more than 300,000 files without git) never counts as done.
- **Stop a determined agent.** It prevents shortcuts and is not a security boundary. See [SECURITY.md](SECURITY.md).
- **Save tokens.** It continues where Claude would have stopped, and reviews cost extra. Limits are configurable.
- **Promise anything about Gemini.** Its command line follows the official documentation but has not been tested live.
- **Run the watcher on Windows.** Skill and hooks avoid platform-specific code there, but are untested.

## Compared with earlier work

| | Who decides that it is done | After a crash or limit |
| --- | --- | --- |
| [`/goal`](https://code.claude.com/docs/en/goal) (built in) | A small model reads the conversation. It runs no commands | Stays set; continues when you resume the session |
| [Ralph Loop](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/ralph-loop) | Claude itself, by printing an agreed text, or an iteration limit | Not covered |
| [unlazy](https://github.com/Leonxlnx/unlazy) | Gates with commands in a file inside the project, optional Stop hook | Not covered |
| claude-ceo-mode | Gates with commands that this tool ran, plus a review by another model | Watcher continues, waits or hands over |

`/goal` needs no installation and is enough for many tasks. unlazy covers planning and splitting up large work far more thoroughly. The idea of gates with commands and the loop guard that compares states instead of timestamps come from unlazy. The code here was written from scratch.

## Tests

```bash
python3 -m unittest discover -s tests
```

The tests use a throwaway home directory and stand-ins for `claude`, `codex` and `gemini`. They need no network and no account, and therefore say nothing about a real session. For that there is a [guide for an acceptance run](docs/acceptance.md). Faster, three modules at a time: `cd tests && ls test_*.py | xargs -n1 -P3 python3 -m unittest`.

## License

[MIT](LICENSE), Copyright 2026 [Rainer Roloff](https://rainerroloff.de).

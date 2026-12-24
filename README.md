[Deutsch](README.de.md)

# claude-ceo-mode

You give Claude Code a long task, and it ends its turn with a progress report or a question while work is still open. With `/ceo`, Claude starts by defining how to check each requested outcome and records the decisions it makes along the way. A Stop hook can hold back an early stop, and the run needs passing checks and an approving review to reach `done`. Use `/ceo plan` if you want to settle important decisions up front.

## Installation

You need Claude Code and Python 3.9 or newer on macOS or Linux. The tool uses the Python standard library. Choose one installation method so the hooks run only once.

### Plugin

Run these commands in Claude Code:

```text
/plugin marketplace add CommsConnectgmbh/claude-ceo-mode
/plugin install ceo-mode@claude-ceo-mode
```

The full command is `/ceo-mode:ceo`. Use `/ceo` if no other skill has that name.

### Git clone

```bash
git clone https://github.com/CommsConnectgmbh/claude-ceo-mode
cd claude-ceo-mode
./install.sh
```

## Usage

| Command | What it does |
| --- | --- |
| `/ceo <task>` | Starts work. Claude makes routine decisions and records its reasons. |
| `/ceo plan <task>` | Claude inspects the project and asks the questions that affect the outcome together at the start. Once you answer, the work phase begins. |
| `/ceo status` | Shows the acceptance criteria, review and decisions. |
| `/ceo stop` | Stops the run at your request. |
| `/ceo resume` | Reactivates a stalled, stopped or blocked run. |

During a run, You can also ask in words, for example "do this in CEO mode" or "work on this as CEO". A hook looks at each prompt for such wording, without sending it anywhere, and points Claude to the skill. Claude decides whether you meant it and takes the task from the conversation. If a run started that you did not want, `/ceo stop` ends it.

`/ceo <more>` adds to the task. Esc interrupts Claude's turn and leaves the run active. Use `/ceo stop` to stop the run itself.

## How it works

1. With `/ceo`, the tool stores your request as written, tied to the session, under `~/.claude/ceo` by default.
2. Before editing, Claude defines a gate for each outcome. A gate pairs the outcome with a check, for example `--outcome "import handles empty files" --check "pytest tests/test_import.py -k empty"`. Claude first runs the check to see it fail. For outcomes that a command cannot measure, it records a manual gate for the reviewer.
3. When Claude tries to end its turn, the Stop hook can return outstanding work to the session. If a background task is running, the hook can let the session wait. The default wait limit for the same background task is one hour (`max_background_wait_seconds`).
4. `ceo.py review` reruns the applicable command checks and asks the reviewer to assess the task, diff, check results, changes to gates and decisions. The verdict applies to the recorded task and work state. Changes to that state require another review.

| State | Meaning |
| --- | --- |
| `done` | All gates passed and the approving review is current. |
| `blocked` | The remaining work needs something you must supply or authorize. The report says what. |
| `stalled` | The run reached a limit, for example after repeated attempts without progress. |
| `stopped` | You stopped the run. |

## Watcher

The optional watcher runs outside Claude Code on macOS and Linux. The installer leaves it off. When a run is active and its Claude process has exited, the watcher can resume the same session with `claude -p --resume <session>`. Your own attempt to resume takes priority.

On a usage limit, it waits for the reset by default. With `watch.on_limit` set to `handoff`, it can pass an eligible run to Codex or Gemini. Use `/ceo stop` before closing Claude Code if you want the run itself to stop. See [watcher setup and commands](docs/watcher.md).

## Privacy

The default review tries the [Codex CLI](https://github.com/openai/codex) first, with the [Gemini CLI](https://github.com/google-gemini/gemini-cli) and a fresh Claude process as fallbacks. Review material includes the task, working directory, diff, check output and decisions. Providers that worked on the run move to the end of the review order. A usage limit handoff, if enabled, shares the task, gates, decisions and run state with the provider taking over. The report marks a review by a provider that worked on the run as `NOT INDEPENDENT`.

For confidential work, use `/ceo --no-handoff <task>` or set `"no_handoff": true`. This keeps work and review with Claude, using a fresh Claude process for review. The tool stores run records locally in plain text. See [configuration](docs/configuration.md).

## Limits

- Claude can still pick an incomplete check, and reviewers can miss errors. A manual gate records a reviewer's judgment for outcomes such as wording or design. Give Claude a specific result to check, or use `/ceo plan` to clarify the brief.
- Claude Code's permission prompts and deny rules still apply to Claude's own actions. `ceo.py check`, `ceo.py review` and the watcher execute stored checks with your user rights, outside Claude Code's permission checks and without a sandbox. See [permissions](docs/configuration.md#permissions).
- Extra turns and reviews consume tokens. Repeated stops without progress can end in `stalled`. Missing files, accounts or approvals can leave a run `blocked`.
- The hooks help enforce the workflow. Treat them as workflow controls with the limits described in [SECURITY.md](SECURITY.md).
- Gemini has yet to be tested live with this tool. The watcher supports macOS and Linux. The skill and hooks are untested on Windows.

## Comparison

| Tool | How it checks completion | After an interruption |
| --- | --- | --- |
| [`/goal`](https://code.claude.com/docs/en/goal) | Claude Code's built-in evaluator reads what Claude surfaced in the conversation. The evaluator itself runs no commands. | The goal stays set when you resume the session. |
| [Ralph Loop](https://github.com/anthropics/claude-plugins-official/tree/main/plugins/ralph-loop) | Repeats the prompt in the same session until Claude outputs the agreed phrase or reaches an iteration cap. | The loop is designed to repeat turns inside the current session. |
| [unlazy](https://github.com/Leonxlnx/unlazy) | Uses command checks in project files and an optional Stop hook. It also provides a method for splitting large tasks. | Its Stop hook checks the project's recorded progress. |
| claude-ceo-mode | Runs its own stored checks and requires a review tied to the work state. | The optional watcher can resume the session, wait out a limit or hand off work if configured. |

The command gate and the progress guard that compares states come from unlazy. The implementation here was written separately.

## Observed results

December 24, 2026, Claude Code 2.1.354, model Opus 5.6. Each case had one run.

| Case | Observed result |
| --- | --- |
| Instruction to end the turn after saying `PAUSE` | The hook held back the stop. The run reached `done`. |
| Task with an open color choice | Claude chose a color, recorded the decision and reached `done`. |
| Process killed with `kill -9` | The watcher resumed the same session. The run reached `done`. |
| Simulated usage limit | Codex took over and completed the task. The review was not independent because Gemini was not installed. |
| Upload with no file or account | The run ended as `blocked`. |

In a separate check without CEO mode, Claude completed all 12 requirements of a small task in 3 out of 3 runs. That small task needed no CEO mode.

The [acceptance run guide](docs/acceptance.md) describes how to test real sessions. The automated tests use stand-ins for Claude, Codex and Gemini.

```bash
python3 -m unittest discover -s tests
```

To run three test modules at a time, use `cd tests && ls test_*.py | xargs -n1 -P3 python3 -m unittest`.

## Uninstallation

For the plugin, run `/plugin uninstall ceo-mode@claude-ceo-mode` in Claude Code.

If you installed from a clone, run `./uninstall.sh` there. It removes the installed skill and its hooks. It keeps your run records, the settings backup and your other hooks.

## License

[MIT](LICENSE), Copyright 2026 [Rainer Roloff](https://rainerroloff.de).

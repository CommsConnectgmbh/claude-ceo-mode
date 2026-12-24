# Configuration

Optional file: `~/.claude/ceo/config.json` (or `$CLAUDE_CONFIG_DIR/ceo/config.json`, or `$CEO_HOME/config.json`). Only list what you want to change. If the file is broken, new runs, reviews and the watcher refuse to work, because falling back to defaults could undo a privacy setting.

```json
{
  "no_handoff": false,
  "review": { "providers": ["codex", "claude"] },
  "watch": { "on_limit": "handoff" }
}
```

| Setting | Default | Meaning |
| --- | --- | --- |
| `max_blocks_without_progress` | 5 | Stops held back in a row without progress before the run becomes "stalled". Never more than Claude Code's own cap minus 2 (see below). |
| `max_blocks_total` | 50 | Same, for the whole run, even with progress. |
| `max_background_wait_seconds` | 3600 | How long a run may wait for the same background task. After that the session is woken up and stops are held back again. At most 86400. |
| `check_timeout_seconds` | 600 | Time limit of a check. Per gate: `gate add --timeout`. |
| `no_handoff` | false | New runs stay with Claude only. |
| `review.providers` | codex, gemini, claude | Order of reviewers. The next one is asked if one fails. Providers that worked on the task (Claude always did) come last; if one of them has to review, the report says "NOT INDEPENDENT". |
| `review.timeout_seconds` | 900 | Time limit per reviewer. |
| `review.max_reviews` | 10 | Verdicts per run. Any new check output, even another duration, voids a verdict; this limit keeps that from going on forever. |
| `review.max_diff_chars` | 200000 | Longer diffs are cut, and the reviewer is told. |
| `watch.interval_seconds` | 60 | Pause between passes. |
| `watch.quiet_seconds` | 60 | A run changed more recently than this is left alone. |
| `watch.on_limit` | wait | `wait` for the reset, or `handoff` to another provider. |
| `watch.handoff_providers` | codex, gemini | Order for the handoff. |
| `watch.limit_retry_seconds` | 1800 | Pause if the reset time is unknown or the handoff failed. |
| `watch.max_limit_retries` | 48 | Attempts in a row that end in a limit, then "stalled". |
| `watch.backoff_seconds` | 60 | Pause after a continuation without progress; doubles each time. |
| `watch.max_resumes_without_progress` | 3 | Then "stalled". |
| `watch.max_resumes_total` | 20 | Then "stalled". |
| `watch.idle_timeout_seconds` | 7200 | A continued session without any output for this long is ended. Also the time limit of a handoff. |
| `watch.max_parallel` | 2 | Runs handled at the same time. |
| `commands` | | Command lines, see below. |

## Independent reviewers only

Claude always counts as a participant. Without it in the list, a run stays open if no other reviewer answers:

```json
{ "review": { "providers": ["codex", "gemini"] } }
```

After a handoff the provider that took over is a participant as well. To rule that out too, do not list the same provider in `review.providers` and `watch.handoff_providers`. "Claude only" runs are always reviewed by a fresh Claude process.

## Commands

Each is a list of arguments. The prompt arrives on stdin. `{session}`, `{output}` and `{policy}` (a policy file for Gemini, written for each call) are replaced.

| Setting | Default |
| --- | --- |
| `commands.claude_resume` | `claude -p --resume {session} --output-format stream-json --verbose` |
| `commands.claude_review` | `claude -p --tools Read,Grep,Glob --strict-mcp-config --no-session-persistence --output-format json` |
| `commands.codex_review` | `codex exec --sandbox read-only --skip-git-repo-check --ephemeral -o {output} -` |
| `commands.codex_work` | `codex exec --sandbox workspace-write --skip-git-repo-check -o {output} -` |
| `commands.gemini_review` | `gemini --approval-mode default --policy {policy} --output-format text` |
| `commands.gemini_work` | `gemini --approval-mode auto_edit --policy {policy} --output-format text` |

Keep `--output-format stream-json --verbose` in `claude_resume`; limits are recognised from it.

**Gemini has not been tested live.** Its commands follow the [official documentation](https://github.com/google-gemini/gemini-cli/tree/main/docs). `--approval-mode plan` is not used for reviews: without a terminal, Gemini CLI may leave plan mode by itself and then [approves every tool](https://github.com/google-gemini/gemini-cli/blob/main/docs/cli/plan-mode.md#non-interactive-execution). The policy file therefore allows a review only four tools for reading files and denies all others. For a handoff it denies the way through plan mode; Gemini can then edit files but run no shell commands. If you use Gemini's folder trust, a folder you have not trusted makes the call fail, and the next provider is asked.

## Permissions

A `claude -p` session cannot ask you. What your settings do not allow is denied. For unattended runs, allow what the task needs in `~/.claude/settings.json`, for example:

```json
{ "permissions": { "allow": [
  "Bash(python3 \"/home/me/.claude/skills/ceo/scripts/ceo.py\" status:*)",
  "Bash(python3 \"/home/me/.claude/skills/ceo/scripts/ceo.py\" check:*)",
  "Bash(python3 \"/home/me/.claude/skills/ceo/scripts/ceo.py\" review:*)",
  "Bash(python3 \"/home/me/.claude/skills/ceo/scripts/ceo.py\" decide:*)",
  "Bash(python3 \"/home/me/.claude/skills/ceo/scripts/ceo.py\" finish:*)"
] } }
```

**Know what this allows.** `check` and `review` run the stored commands of the gates as normal processes with your user rights, without Claude Code's permission rules and without a sandbox. After a handoff the watcher runs them as well. Whoever allows `check` or `review` in general allows every command stored in a gate, and everything these commands call: with `npm test` as a check, that is whatever the project's scripts and tests contain at that moment, including what Claude has just written there. If that is too much, leave `check` and `review` out and approve them one by one, or run Claude Code in a container or virtual machine.

`gate add` and `gate change` are missing on purpose: they store new commands. Do not allow them in general. That would amount to allowing any shell command.

Claude Code asks again for commands it cannot analyse, for example a check with `$(...)`, even if a rule matches. In an unattended session such a `gate add` is denied. The skill therefore tells Claude to keep checks plain and to put longer ones into a file.

A continued session does not inherit the permission mode of the earlier one. Set it yourself if you want one, for example by adding `"--permission-mode", "acceptEdits"` to `commands.claude_resume`.

## Claude Code's own cap

Claude Code ends a turn after 8 held-back stops in a row without a tool call, whatever a hook says (`CLAUDE_CODE_STOP_HOOK_BLOCK_CAP`). This tool gives up earlier, so that you get a clear "stalled" message.

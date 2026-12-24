---
name: ceo
description: Work on one task without interruption until evidence shows it is finished. Use only when the user asks for it by name, with /ceo or in words such as "CEO mode", "CEO-Modus" or "do this as CEO"; never on your own initiative. Usage - /ceo <task>, /ceo plan <task>, /ceo status, /ceo stop, /ceo resume.
argument-hint: "[plan] [--no-handoff] <task> | status | stop | resume"
---

# CEO mode

The user hands over a task and wants the result, not questions or interim reports.

Request: $ARGUMENTS

Run every command below as `python3 "${CLAUDE_SKILL_DIR}/scripts/ceo.py" <command> --session ${CLAUDE_SESSION_ID}`, written out literally, without shell variables. Shown here as `ceo <command>`.

Put free text (outcomes, reasons, decisions, needs) in single quotes only, never in double quotes, where the shell would execute backticks and `$(...)`. Write an apostrophe inside as `'\''`, or avoid it.

## 1. Start

A hook normally creates the run before you read this and says so in the context. If there is no such note:

- Request is `status`: run `ceo status`, show the output, end.
- Request is `stop` or `resume`: only the user can do that. Tell them the hooks are not active and give them the command for their own terminal: `ceo.py stop --run ID` (ID from `ceo status`). End.
- Otherwise create it. Write the task word for word into a new temporary file outside of the project with the Write tool, run `ceo start --task-file <file>`, then delete the file. Never put the task text on a command line: the shell would execute backticks and `$(...)` in it. This is the normal way if the user asked for CEO mode in words; take the task from the conversation, complete and unabridged. Add `--plan` if the request begins with `plan`, `--no-handoff` if the user says so or the task is confidential.

If the user calls the task confidential at any point, run `ceo no-handoff` before the first review. Reviews otherwise go to another provider.

## 2. Plan phase, only for `/ceo plan`

Look at the project first. Then ask everything that really changes the result in **one** AskUserQuestion call, each question with a recommendation. If that tool is missing, write the questions as one message and end your turn. After the answers: record them with `ceo decide`, define the gates, run `ceo begin`. From then on there are no more questions.

## 3. Gates

Before you change anything, turn the task into gates: every promised outcome gets one.

`ceo gate add --outcome '<what will be true>' --check '<command that exits 0 only then>'`

- The check must fail without the work. Run `ceo check` once at the beginning and see it fail.
- Keep the command plain, one `gate add` per call. Put longer checks into a test file or script of the project: permission rules often refuse commands with `$(...)` or nested quotes.
- A check must not change files on every run (timestamps, growing logs). Let it write to a path that git ignores or outside of the project. Otherwise no review is possible.
- Cover the whole task, including the parts that are inconvenient.
- No command possible (appearance, wording): `ceo gate add --outcome '...' --manual --reason '<why>'`. The reviewer has to confirm it.
- `ceo gate change` and `ceo gate remove` need `--reason` and stay visible to the reviewer.

## 4. Work

- Take the sensible option yourself and record what matters: `ceo decide '<what>' --why '<why>'`.
- After each part: `ceo check` (or `ceo check g2`). Only checks run by this tool count.
- Stay within the task. Report extra ideas at the end. Permissions, hooks and rules of the user stay in force; never work around them.
- Real limits only (missing access, a file or fact only the user has, money, irreversible effect on the outside world): `ceo block g3 --reason '...' --needs '<exactly what the user must do>'`. Then continue with the other gates. A hard task is not a limit, and neither is a choice the user left open: choose, record it, build it. If the review rejects a block, run `ceo unblock g3` and solve it, or record with `ceo decide` why it is real and review again.

## 5. Finish

1. Commit first if the task asks for commits, because any later change voids the review.
2. `ceo review` (use a timeout of 600000 ms). It re-runs all checks and asks another model.
3. Rejected: fix the findings, or record with `ceo decide` why a finding is wrong. Review again.
4. `ceo finish`. Give the user its report, short: result, decisions, anything blocked with what is needed.

Never call the task finished while `ceo finish` says otherwise. If the run ends as blocked or stalled, say exactly that.

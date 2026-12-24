# Security

## Reporting

Please report vulnerabilities privately through GitHub: **Security > Report a vulnerability** in this repository. Do not open a public issue.

## What this tool can do on your machine

- **It runs shell commands.** Gate checks are shell commands that Claude writes. `ceo.py check`, `ceo.py review` and the watcher execute them with your user rights. They run as normal processes, outside of Claude Code's permission rules and without a sandbox. Allowing `ceo.py check` or `ceo.py review` in general therefore allows every command stored in a gate, and whatever it calls: a check like `npm test` runs the project's code as it is at that moment, including what an agent has just written there. A look at `ceo.py gate add` shows the command, not the scripts behind it. Do not put `ceo.py gate add` or `ceo.py gate change` on your allow list. If you need a real boundary, run Claude Code in a container or virtual machine.
- **It sends your work to other providers.** By default a review goes to Codex, then Gemini. The prompt contains the task, gates, check output, decisions and the diff. Files that look like secrets (`.env`, keys, keystores, `.npmrc` and similar) are listed by name only, but the reviewer can read files in the working directory, and check output is included as it is. "Claude only" is checked again under a lock right before each provider starts; what a running provider already received cannot be taken back. The material is collected once per review, and a stopped or replaced run asks no further reviewer. Use `/ceo --no-handoff <task>` or `"no_handoff": true` to keep everything with Claude.
- **The watcher starts Claude without you.** It adds no permission flags. What a continued session may do depends on your settings and on `commands.claude_resume`. If you add `--dangerously-skip-permissions` there, unattended sessions run without any prompt. That is your decision, and not recommended outside of a sandbox.
- **Handoff gives another agent write access** to the working directory (`codex exec --sandbox workspace-write`, `gemini --approval-mode auto_edit` with a policy file). It is off by default. Afterwards the gate checks run outside of that agent's sandbox. If a check runs project files, it also runs what the agent wrote there.

## What it is not

It is not a security boundary against the agent. Evidence and verdicts are signed with a local key, so text typed into the state file does not count. An agent with shell access as your user could still read the key or remove the hooks. The signature prevents shortcuts, not attacks.

Content from the repository reaches the reviewer. A manipulated file could try to influence the verdict. The verdict must carry a one-time id, so quoted text cannot pass as a verdict, but a model can still be misled.

## Known limits

- **Files can change at the last moment.** No tool can lock out other programs. Something may write a file between the last fingerprint and the moment the result is stored. The report of a finished run therefore names the fingerprint, and the commit in a git repository, that "done" applies to.
- **A short overlap with the watcher.** If you open a session while the watcher's process is working on it, both exist until the watcher has noticed and ended its own.
- **A run belongs to a session, not to a folder.** The hooks follow the session id, also when the session changes its directory. Another session in the same folder is not held.
- **The reviewer may have taken part.** If nobody else answers, a provider that worked on the run reviews it, and the report says "NOT INDEPENDENT". `review.providers` rules that out, see the [example](docs/configuration.md#independent-reviewers-only).
- **Background work postpones the loop guard.** While a run waits for the same background task, stops are let through and not counted. `max_background_wait_seconds` ends that; then stops are held back and counted again.
- **settings.json has no lock.** The installer checks for other changes directly before it replaces the file. A write in the instant between the two would be lost. The installer keeps a backup of the file from before the installation.
- **A linked `skills` folder is followed**, because that is common with dotfiles. Removal deletes only the fixed list of our own files in `skills/ceo` and Python's cache folder `scripts/__pycache__`, and refuses if `ceo` or `ceo/scripts` itself is a link.

State lives in `~/.claude/ceo` (directories 0700, files 0600) and contains your tasks, check output, prompts and logs in plain text. Delete `runs/<id>` when you no longer need it.

# The watcher

`ceo_watch.py` runs outside of Claude Code. It finds active runs whose Claude process is gone and continues them with `claude -p --resume <session>`. It is optional, and the installer never starts it.

```bash
W=~/.claude/skills/ceo/scripts/ceo_watch.py
python3 $W --dry-run   # what would happen
python3 $W --once      # one pass; waits until the sessions it started have ended
python3 $W             # keep watching
```

macOS and Linux only.

## When it acts

Only if all of this is true: the run is active and the current one of its session (not in planning, stopped, stalled or finished), neither the session's process nor an earlier child is alive (process id and start time), no other process has the session open (Claude Code's session files and the process list), nothing changed in the last minute, and no other watcher holds the run.

**You always go first.** Starting, stopping and resuming use one claim per session. If you open the session while the watcher is about to start, it does not start. If its process is already working (Claude, or another provider after a handoff), the watcher ends that process, and only that one, and leaves the session to you. Files can be half finished then, so look at `git status`. If the watcher itself is no longer running, nobody ends its child; the note at the start of your session names the process id.

`/ceo stop` also ends a process the watcher has started. Stalled runs are reported with their reason, but only `/ceo resume` continues them.

**Closing Claude Code does not stop a run.** If you want it to end, type `/ceo stop` first, or `python3 ~/.claude/skills/ceo/scripts/ceo.py stop --run <id>` in your terminal.

An open Claude Code window that waits at a usage limit counts as alive. Claude Code can continue by itself there. The watcher takes over only once that process has ended.

## Usage limits

With `watch.on_limit: "wait"` (default) it waits until the reset time and continues. With `"handoff"` it gives Codex, then Gemini, a brief with task, gates, decisions and state, and lets it work in the same directory. After that the watcher runs the checks, outside of any sandbox and with your user rights, and asks for a review. If the run is still open when the limit ends, Claude continues.

Runs marked "Claude only" and runs without gates are never handed over.

## Autostart

Use the full path to `python3`, and set a `PATH` that contains `claude` (and `codex`, `gemini`).

**macOS**, `~/Library/LaunchAgents/ceo-mode.watch.plist`, then `launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/ceo-mode.watch.plist`:

```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>ceo-mode.watch</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/python3</string>
    <string>/Users/me/.claude/skills/ceo/scripts/ceo_watch.py</string>
  </array>
  <key>EnvironmentVariables</key><dict>
    <key>PATH</key><string>/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
  </dict>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>AbandonProcessGroup</key><true/>
  <key>StandardOutPath</key><string>/Users/me/.claude/ceo/watch.log</string>
  <key>StandardErrorPath</key><string>/Users/me/.claude/ceo/watch.log</string>
</dict></plist>
```

macOS protects external volumes and folders such as Desktop and Documents from background services. If a project is in such a place, the continuation fails and `~/.claude/ceo/runs/ID/logs/*.err` says "Can't read the current directory (EPERM)". Then start the watcher from a terminal, or let the service start through a program that has Full Disk Access in System Settings. Test it once with a real run in that folder.

**Linux**, `~/.config/systemd/user/ceo-mode-watch.service`, then `systemctl --user enable --now ceo-mode-watch`:

```ini
[Unit]
Description=ceo-mode watcher

[Service]
ExecStart=/usr/bin/python3 %h/.claude/skills/ceo/scripts/ceo_watch.py
Environment=PATH=%h/.local/bin:/usr/local/bin:/usr/bin:/bin
Restart=on-failure
KillMode=process

[Install]
WantedBy=default.target
```

**cron**: `*/5 * * * * PATH=... python3 ~/.claude/skills/ceo/scripts/ceo_watch.py --once`. Overlapping calls are harmless.

If you stop the watcher, sessions it has started continue. The next watcher recognises them.

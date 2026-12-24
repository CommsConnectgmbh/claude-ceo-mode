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

Only if all of this is true: the run is active (not in planning, stopped, stalled or finished), neither the session's process nor an earlier child is alive (process id and start time), no other process has the session open (Claude Code's session files and the process list), nothing changed in the last minute, and no other watcher holds the run.

**Closing Claude Code does not stop a run.** If you want it to end, type `/ceo stop` first, or `python3 ~/.claude/skills/ceo/scripts/ceo.py stop --run <id>` in your terminal.

An open Claude Code window that waits at a usage limit counts as alive. Claude Code can continue by itself there. The watcher takes over only once that process has ended.

## Usage limits

With `watch.on_limit: "wait"` (default) it waits until the reset time and continues. With `"handoff"` it gives Codex, then Gemini, a brief with task, gates, decisions and state, and lets it work in the same directory. After that the watcher runs the checks and asks for a review. If the run is still open when the limit ends, Claude continues.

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

#!/usr/bin/env bash
# Install claude-ceo-mode into ~/.claude (or $CLAUDE_CONFIG_DIR). Safe to run again.
# Backs up settings.json, keeps all other hooks, starts nothing in the background.
set -euo pipefail
command -v python3 >/dev/null || { echo "python3 (3.9 or newer) is required." >&2; exit 1; }
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/tools/installer.py" install

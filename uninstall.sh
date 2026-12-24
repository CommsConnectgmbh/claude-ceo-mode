#!/usr/bin/env bash
# Remove claude-ceo-mode from ~/.claude (or $CLAUDE_CONFIG_DIR). Other hooks and your run records stay.
set -euo pipefail
command -v python3 >/dev/null || { echo "python3 (3.9 or newer) is required." >&2; exit 1; }
exec python3 "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)/tools/installer.py" uninstall

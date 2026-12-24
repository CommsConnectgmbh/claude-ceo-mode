#!/usr/bin/env python3
"""Install or remove claude-ceo-mode in a Claude Code configuration directory.

Used by install.sh and uninstall.sh. Only entries that point to our own hook script are touched in
settings.json. If the file was not changed since the installation, uninstalling restores it byte for byte.
"""

import argparse
import copy
import hashlib
import json
import os
import shutil
import stat
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCE = os.path.join(REPO, "skills", "ceo")
FILES = ["SKILL.md"] + ["scripts/" + n for n in (
    "ceo.py", "ceo_agents.py", "ceo_core.py", "ceo_hook.py", "ceo_limits.py", "ceo_watch.py")]
MANIFEST = ".ceo-mode-install.json"


class InstallError(Exception):
    pass


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def write(path, data, mode=0o600):
    """Atomic, keeps the mode of an existing file and follows a symlinked settings.json."""
    path = os.path.realpath(path)
    if os.path.exists(path):
        mode = stat.S_IMODE(os.stat(path).st_mode)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-ceo-", dir=os.path.dirname(path))
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def parse_settings(raw, path):
    if raw is None or not raw.strip():
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError as exc:
        raise InstallError("%s is not valid JSON (%s). Nothing was changed." % (path, exc))
    hooks = data.get("hooks", {}) if isinstance(data, dict) else None
    if not isinstance(hooks, dict) or not all(
            isinstance(groups, list) and all(isinstance(g, dict) and isinstance(g.get("hooks", []), list) for g in groups)
            for groups in hooks.values()):
        raise InstallError("%s has an unexpected structure. Nothing was changed." % path)
    return data


def dump(data):
    return (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def our_hooks(target):
    with open(os.path.join(REPO, "hooks", "hooks.json"), encoding="utf-8") as fh:
        hooks = json.load(fh)["hooks"]
    for groups in hooks.values():
        for group in groups:
            for hook in group["hooks"]:
                hook["command"] = hook["command"].replace("${CLAUDE_PLUGIN_ROOT}/skills/ceo", target)
    return hooks


def is_ours(hook, target):
    return isinstance(hook, dict) and os.path.join(target, "scripts", "ceo_hook.py") in str(hook.get("command", ""))


def without_ours(data, target, had):
    """Remove our entries and the containers that exist only because of them."""
    data = copy.deepcopy(data)
    hooks = data.get("hooks")
    if hooks is None:
        return data
    for event in list(hooks):
        kept, removed = [], False
        for group in hooks[event]:
            rest = [h for h in group.get("hooks", []) if not is_ours(h, target)]
            if len(rest) == len(group.get("hooks", [])):
                kept.append(group)
                continue
            removed = True
            if rest:
                kept.append(dict(group, hooks=rest))
        hooks[event] = kept
        if removed and not kept and event not in had.get("events", []):
            del hooks[event]
    if not hooks and not had.get("hooks"):
        del data["hooks"]
    return data


def load_manifest(target):
    raw = read(os.path.join(target, MANIFEST))
    if raw is None:
        return None
    try:
        value = json.loads(raw.decode("utf-8"))
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def install(base):
    target = os.path.join(base, "skills", "ceo")
    settings = os.path.join(base, "settings.json")
    manifest = load_manifest(target)
    if os.path.lexists(target) and manifest is None and (not os.path.isdir(target) or os.listdir(target)):
        raise InstallError("%s exists and is not from this project. Nothing was changed." % target)
    if any(c in target for c in '"$`\\\n'):
        raise InstallError("unsupported character in path: " + target)
    raw = read(settings)
    data = parse_settings(raw, settings)
    old = manifest or {}
    hooked = any(is_ours(h, target) for groups in data.get("hooks", {}).values() for g in groups
                 for h in g.get("hooks", []))
    # Entries of ours that are still there mean: what we remembered about the time before is still valid.
    if hooked and "had" in old:
        had, existed, backup = old["had"], old.get("existed", True), old.get("backup")
    else:
        had = {"hooks": "hooks" in data, "events": sorted(data.get("hooks", {}))}
        existed, backup = raw is not None, None
        if raw is not None:
            backup = settings + ".bak-ceo-mode"
            write(backup, raw, stat.S_IMODE(os.stat(settings).st_mode))
    merged = without_ours(data, target, had)
    for event, groups in our_hooks(target).items():
        merged.setdefault("hooks", {}).setdefault(event, []).extend(groups)

    os.makedirs(os.path.join(target, "scripts"), exist_ok=True)
    for name in FILES:
        write(os.path.join(target, name), read(os.path.join(SOURCE, name)), 0o644)
    changed = merged != data
    after = dump(merged) if changed else raw
    record = {"files": FILES, "had": had, "existed": existed, "backup": backup, "settings_sha": sha(after)}
    if not changed and "settings_sha" in old:
        record["settings_sha"] = old["settings_sha"]
    write(os.path.join(target, MANIFEST), dump(record), 0o600)
    if changed:
        write(settings, after)
    print("Installed: %s" % target)
    print("Hooks in %s: %s" % (settings, "added" if changed else "already up to date"))
    if backup and changed:
        print("Backup: " + backup)
    print("Start a new Claude Code session, then type: /ceo <task>")
    print("The watcher is not running. To start it, see docs/watcher.md.")


def uninstall(base):
    target = os.path.join(base, "skills", "ceo")
    settings = os.path.join(base, "settings.json")
    manifest = load_manifest(target)
    raw = read(settings)
    data = parse_settings(raw, settings)
    info = manifest or {}
    if raw is not None:
        backup = read(info["backup"]) if info.get("backup") else None
        untouched = info.get("settings_sha") == sha(raw)
        cleaned = without_ours(data, target, info.get("had", {}))
        if cleaned == data:
            print("No hooks of ours in %s." % settings)
        elif untouched and info.get("existed") is False:
            os.unlink(os.path.realpath(settings))
            print("Removed %s, which the installation had created." % settings)
        elif untouched and backup is not None and parse_settings(backup, info["backup"]) == cleaned:
            write(settings, backup)
            print("Restored %s exactly as it was before." % settings)
        else:
            write(settings, dump(cleaned))
            print("Removed our hooks from %s; your later changes stay." % settings)
    if manifest is None:
        print("No installation found in %s." % target)
        return
    for name in list(info.get("files", FILES)) + [MANIFEST]:
        path = os.path.join(target, name)
        if os.path.normpath(name) == name and not name.startswith("..") and os.path.isfile(path):
            os.unlink(path)
    shutil.rmtree(os.path.join(target, "scripts", "__pycache__"), ignore_errors=True)
    for folder in (os.path.join(target, "scripts"), target):
        if os.path.isdir(folder) and not os.listdir(folder):
            os.rmdir(folder)
    print("Removed the skill. Run records stay in %s; delete them yourself if you no longer need them."
          % os.path.join(base, "ceo"))
    if info.get("backup") and os.path.exists(info["backup"]):
        print("The settings backup stays: " + info["backup"])


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("action", choices=["install", "uninstall"])
    args = ap.parse_args()
    if sys.version_info < (3, 9):
        print("Python 3.9 or newer is required.", file=sys.stderr)
        return 1
    base = os.path.abspath(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))
    os.makedirs(base, exist_ok=True)
    try:
        (install if args.action == "install" else uninstall)(base)
    except (InstallError, OSError) as exc:
        print("Error: %s" % exc, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

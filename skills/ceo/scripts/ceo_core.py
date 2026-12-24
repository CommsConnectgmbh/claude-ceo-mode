"""Shared state, evidence and process handling for claude-ceo-mode. Standard library only."""

import contextlib
import hashlib
import hmac
import json
import os
import re
import secrets
import signal
import stat
import subprocess
import tempfile
import time

SCHEMA = 1
LIVE = ("planning", "active")
ENDED = ("done", "blocked", "stalled", "stopped")
SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", ".pytest_cache", ".mypy_cache",
             ".ruff_cache", ".tox"}
WALK_MAX_FILES = 20000               # read completely up to here; beyond, metadata stands in for the content
WALK_MAX_BYTES = 256 * 1024 * 1024
WALK_LIMIT = 300000                  # beyond this the work state counts as not captured
WAY_OUT = ("Start the run in the folder the task is about, or keep the project in git with generated files in "
           ".gitignore.")

# Variables that tie a process to one running Claude session. Children must not inherit them.
# Configuration such as CLAUDE_CONFIG_DIR or CLAUDE_CODE_USE_BEDROCK is kept.
SESSION_ENV = {
    "CLAUDECODE", "CLAUDE_PID", "CLAUDE_EFFORT", "CLAUDE_PROJECT_DIR", "CLAUDE_ENV_FILE",
    "CLAUDE_PLUGIN_ROOT", "CLAUDE_PLUGIN_DATA", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CODE_CHILD_SESSION",
    "CLAUDE_CODE_SESSION_ATTENDED", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_EXECPATH",
    "CLAUDE_CODE_MESSAGING_SOCKET", "CLAUDE_CODE_MESSAGING_TOKEN", "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CODE_STARTER_READS_FOLDER_SETTINGS", "CLAUDE_CODE_SSE_PORT", "CLAUDE_CODE_REMOTE_SESSION_ID",
}

DEFAULTS = {
    "max_blocks_without_progress": 5,
    "max_blocks_total": 50,
    "max_background_wait_seconds": 3600,
    "check_timeout_seconds": 600,
    "no_handoff": False,
    "review": {
        "providers": ["codex", "gemini", "claude"],
        "timeout_seconds": 900,
        "max_reviews": 10,
        "max_diff_chars": 200000,
    },
    "watch": {
        "interval_seconds": 60,
        "quiet_seconds": 60,
        "on_limit": "wait",
        "handoff_providers": ["codex", "gemini"],
        "limit_retry_seconds": 1800,
        "max_limit_retries": 48,
        "backoff_seconds": 60,
        "max_resumes_without_progress": 3,
        "max_resumes_total": 20,
        "idle_timeout_seconds": 7200,
        "max_parallel": 2,
    },
    "commands": {
        "claude_resume": ["claude", "-p", "--resume", "{session}", "--output-format", "stream-json", "--verbose"],
        "claude_review": ["claude", "-p", "--tools", "Read,Grep,Glob", "--strict-mcp-config",
                          "--no-session-persistence", "--output-format", "json"],
        "codex_review": ["codex", "exec", "--sandbox", "read-only", "--skip-git-repo-check", "--ephemeral",
                         "-o", "{output}", "-"],
        "codex_work": ["codex", "exec", "--sandbox", "workspace-write", "--skip-git-repo-check",
                       "-o", "{output}", "-"],
        "gemini_review": ["gemini", "--approval-mode", "default", "--policy", "{policy}", "--output-format", "text"],
        "gemini_work": ["gemini", "--approval-mode", "auto_edit", "--policy", "{policy}", "--output-format", "text"],
    },
}


class CeoError(Exception):
    """An expected problem with a message meant for the user."""


class CorruptState(CeoError):
    pass


def now():
    return time.time()


def stamp(value=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now() if value is None else value))


def digest(value):
    if not isinstance(value, bytes):
        value = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace")
    return hashlib.sha256(value).hexdigest()


# --- files -----------------------------------------------------------------

def config_dir():
    return os.path.abspath(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or "~/.claude"))


def home():
    return os.path.abspath(os.path.expanduser(os.environ.get("CEO_HOME") or os.path.join(config_dir(), "ceo")))


def private_dir(path):
    os.makedirs(path, mode=0o700, exist_ok=True)
    if stat.S_IMODE(os.stat(path).st_mode) != 0o700:
        os.chmod(path, 0o700)
    return path


def ensure_home():
    private_dir(home())
    private_dir(os.path.join(home(), "runs"))
    private_dir(os.path.join(home(), "sessions"))


def write_atomic(path, data):
    if isinstance(data, str):
        data = data.encode("utf-8")
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=os.path.dirname(path))  # mkstemp creates 0600
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def open_private(path, mode="wb"):
    flags = os.O_CREAT | os.O_WRONLY | (os.O_APPEND if "a" in mode else os.O_TRUNC)
    return os.fdopen(os.open(path, flags, 0o600), mode)


def read_tail(path, limit=2000):
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            fh.seek(max(0, fh.tell() - limit))
            return fh.read().decode("utf-8", "replace")
    except OSError:
        return ""


class Locked(CeoError):
    pass


@contextlib.contextmanager
def lock(path, timeout=10.0):
    """Exclusive advisory lock. The kernel releases it when the holder dies, so it cannot go stale."""
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        deadline = time.monotonic() + timeout
        while True:
            try:
                _try_lock(fd)
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise Locked("another process is using this right now, try again in a moment: " + path)
                time.sleep(0.02)
        yield
    finally:
        os.close(fd)


def _try_lock(fd):
    try:
        import fcntl
    except ImportError:
        import msvcrt
        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
    else:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)


def load_config(strict=False):
    """Defaults merged with config.json. strict refuses a broken file, because silently falling
    back to defaults could undo a privacy setting such as no_handoff."""
    merged = json.loads(json.dumps(DEFAULTS))
    path = os.path.join(home(), "config.json")
    try:
        with open(path, encoding="utf-8") as fh:
            own = json.load(fh)
        if not isinstance(own, dict):
            raise ValueError("not a JSON object")
        for key, value in own.items():
            if isinstance(merged.get(key), dict):
                if not isinstance(value, dict):
                    raise ValueError("%s must be an object" % key)
                merged[key].update(value)
            else:
                merged[key] = value
    except FileNotFoundError:
        pass
    except (OSError, ValueError) as exc:
        if strict:
            raise CeoError("config.json is unusable (%s): %s" % (exc, path))
        return json.loads(json.dumps(DEFAULTS))
    return merged


# --- run state -------------------------------------------------------------

def run_dir(run_id):
    if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", run_id or ""):
        raise CeoError("invalid run id: %r" % (run_id,))
    return os.path.join(home(), "runs", run_id)


def state_path(run_id):
    return os.path.join(run_dir(run_id), "state.json")


def pointer_path(session):
    return os.path.join(home(), "sessions", hashlib.sha256(session.encode("utf-8", "replace")).hexdigest()[:32])


def run_for_session(session):
    """Run id bound to this session, or None. Touches nothing for unrelated sessions."""
    if not session:
        return None
    try:
        with open(pointer_path(session), encoding="ascii") as fh:
            return fh.read(64).strip()
    except FileNotFoundError:
        return None


def load(run_id):
    try:
        with open(state_path(run_id), encoding="utf-8") as fh:
            st = json.load(fh)
    except FileNotFoundError:
        raise CorruptState("no state for run %s" % run_id)
    except (OSError, ValueError) as exc:
        raise CorruptState("state of run %s is unreadable: %s" % (run_id, exc))
    problem = misshapen(st, run_id)
    if problem:
        raise CorruptState("state of run %s has an unexpected shape: %s" % (run_id, problem))
    return st


NUMBER, OPTIONAL = (int, float), (dict, type(None))
SHAPE = {"task": str, "cwd": str, "session": str, "status": str, "updated_at": NUMBER, "gates": list, "decisions": list,
         "events": list, "amendments": list, "reviews": list, "authors": list, "progress": dict, "watch": dict,
         "owner": OPTIONAL, "runner": OPTIONAL, "limit": OPTIONAL, "waiting": OPTIONAL}
INNER = {"progress": {"blocks": NUMBER, "total": NUMBER, "seen": list}, "limit": {"until": NUMBER},
         "watch": {"no_progress": NUMBER, "total": NUMBER, "retry_at": NUMBER, "limit_hits": NUMBER},
         "waiting": {"since": str, "tasks": list}, "gates": {"id": str, "kind": str, "outcome": str},
         "decisions": {"what": str, "why": str}, "amendments": {"text": str}, "events": {"event": str},
         "reviews": {"findings": list}}


def misshapen(st, run_id):
    """The first field that would make later code fail, or None."""
    if not isinstance(st, dict) or st.get("schema") != SCHEMA or st.get("id") != run_id:
        return "schema or id"
    for name, kind in SHAPE.items():
        if not isinstance(st.get(name), kind):
            return name
    for name, fields in INNER.items():
        for entry in st[name] if isinstance(st[name], list) else [st[name]]:
            if entry is None and name in ("limit", "waiting"):
                continue
            if not isinstance(entry, dict) or not all(isinstance(entry.get(f), t) for f, t in fields.items()):
                return name
    return None


def save(st):
    st["rev"] = st.get("rev", 0) + 1
    st["updated_at"] = now()
    write_atomic(state_path(st["id"]), json.dumps(st, indent=1, ensure_ascii=False) + "\n")


@contextlib.contextmanager
def edit(run_id, timeout=10.0):
    """Load, change and save one run under its lock. Nothing is saved if the body raises."""
    path = run_dir(run_id)
    if not os.path.isdir(path):
        raise CorruptState("no state for run %s" % run_id)
    with lock(os.path.join(path, "state.lock"), timeout):
        st = load(run_id)
        yield st
        save(st)


def session_lock(session):
    """The one claim per session: whoever starts, stops, resumes or takes over a run holds it.
    Always taken before a run's own lock."""
    return lock(pointer_path(session) + ".lock")


@contextlib.contextmanager
def claim(run_id):
    """edit(), while also holding the claim of the run's session."""
    with session_lock(load(run_id)["session"]), edit(run_id) as st:
        yield st


def reactivate(st):
    """Make an ended run the active one of its session. Needs claim(); refuses while another run is live."""
    current = run_for_session(st["session"])
    if current != st["id"]:
        with contextlib.suppress(CorruptState):
            if current and load(current)["status"] in LIVE:
                raise CeoError("the session already works on run %s; stop that one first" % current)
        write_atomic(pointer_path(st["session"]), st["id"])
    st["status"], st["ended_at"] = "active", None


def withdrawn(st):
    """Why a child started by the watcher has to end early, or None. The user always goes first."""
    if st["status"] == "stopped":
        return "the user stopped the run"
    if (st["runner"] or {}).get("yield"):
        return "the user continues the session"
    return None


def list_runs():
    try:
        names = sorted(os.listdir(os.path.join(home(), "runs")))
    except FileNotFoundError:
        return []
    return [n for n in names if re.fullmatch(r"[0-9]{8}-[0-9]{6}-[0-9a-f]{6}", n)]


def event(st, name, **detail):
    st["events"].append(dict(at=stamp(), event=name, **detail))


def create_run(task, session, cwd, plan=False, no_handoff=False, owner=None):
    """Create a run, or return the live one this session already has. Returns (state, created)."""
    task = (task or "").strip()
    if not task:
        raise CeoError("the task is empty")
    if not session:
        raise CeoError("no session id: pass --session, or run this from inside Claude Code")
    cwd = os.path.realpath(cwd)
    if not os.path.isdir(cwd):
        raise CeoError("working directory does not exist: " + cwd)
    ensure_home()
    with session_lock(session):
        existing = run_for_session(session)
        if existing:
            with contextlib.suppress(CorruptState):  # a broken old run must not prevent a new one, a busy one must
                if load(existing)["status"] in LIVE:
                    with edit(existing) as st:
                        st["no_handoff"] = bool(st.get("no_handoff") or no_handoff)
                    return st, False
        run_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime(now())) + "-" + secrets.token_hex(3)
        st = {
            "schema": SCHEMA, "id": run_id, "rev": 0, "task": task, "amendments": [], "session": session,
            "cwd": cwd, "status": "planning" if plan else "active", "mode": "plan" if plan else "direct",
            "no_handoff": bool(no_handoff or load_config(strict=True).get("no_handoff")),
            "config_dir": os.environ.get("CLAUDE_CONFIG_DIR") or None,
            "created_at": now(), "ended_at": None, "owner": owner, "runner": None,
            "git_base": git_head(cwd), "dirty_at_start": git_dirty(cwd), "authors": ["claude"],
            "gates": [], "next_gate": 1, "decisions": [], "reviews": [], "events": [],
            "progress": {"seen": [], "blocks": 0, "total": 0}, "waiting": None, "limit": None,
            "watch": {"no_progress": 0, "total": 0, "retry_at": 0, "limit_hits": 0},
        }
        event(st, "started", mode=st["mode"])
        write_atomic(pointer_path(session), run_id)  # first: a crash must not leave an active run that no hook sees
        private_dir(run_dir(run_id))
        save(st)
    return st, True


# --- evidence --------------------------------------------------------------

def signing_key():
    """Per-installation key. Signatures stop evidence typed into the state file from counting.
    This is not a security boundary: whoever can read the key can sign."""
    ensure_home()
    path = os.path.join(home(), "key")
    with lock(path + ".lock"):
        try:
            with open(path, "rb") as fh:
                key = fh.read()
            if len(key) >= 32:
                return key
        except FileNotFoundError:
            pass
        key = secrets.token_bytes(32)
        write_atomic(path, key)
        return key


def sign(record, run_id, key):
    body = {k: v for k, v in record.items() if k != "sig"}
    return hmac.new(key, digest([run_id, body]).encode(), hashlib.sha256).hexdigest()


def signed(record, run_id, key):
    return isinstance(record, dict) and isinstance(record.get("sig"), str) and hmac.compare_digest(
        record["sig"], sign(record, run_id, key))


def gate_def(gate):
    return {k: gate.get(k) for k in ("id", "kind", "outcome", "check", "cwd", "timeout", "reason")}


def block(st, gate_id, reason, needs, key, by="claude"):
    """The only way to block a gate, for Claude and for a provider that took over."""
    gate, reason, needs = find_gate(st, gate_id), str(reason or "").strip(), str(needs or "").strip()
    if not reason or not needs:
        raise CeoError("a block needs a reason and what exactly the user has to provide")
    if gate_state(st, gate, key) == "passed":
        raise CeoError("%s already passed; there is nothing to block" % gate_id)
    gate["blocked"] = {"at": stamp(), "by": by, "reason": reason, "needs": needs}
    event(st, "gate blocked", gate=gate_id, by=by, why=reason)


def find_gate(st, gate_id):
    for gate in st["gates"]:
        if gate["id"] == gate_id:
            if gate.get("removed"):
                raise CeoError("gate %s was removed" % gate_id)
            return gate
    raise CeoError("unknown gate %s; existing: %s" % (gate_id, ", ".join(g["id"] for g in st["gates"]) or "none"))


def gate_state(st, gate, key, review=None):
    """removed, blocked, passed, failed, open, or needs-review (manual gate without confirmation)."""
    if gate.get("removed"):
        return "removed"
    if gate.get("blocked"):
        return "blocked"
    if gate.get("kind") == "manual":
        return "passed" if review and gate["id"] in review.get("manual_confirmed", []) else "needs-review"
    evidence = gate.get("evidence")
    if not signed(evidence, st["id"], key) or evidence.get("gate_def") != digest(gate_def(gate)):
        return "open"
    return "passed" if evidence.get("exit") == 0 else "failed"


def output_digest(gate):
    evidence = gate.get("evidence")
    return digest(str(evidence.get("tail"))) if isinstance(evidence, dict) else None


def review_target(st, key, work):
    """Everything a review vouches for. Any change here voids an earlier verdict."""
    return digest({
        "task": [st["task"], st["amendments"]], "work": work, "decisions": st["decisions"],
        "gates": [[gate_def(g), g.get("removed"), g.get("blocked"), g.get("history"),
                   None if g.get("kind") == "manual" else [gate_state(st, g, key), output_digest(g)]]
                  for g in st["gates"]],
    })


def evaluate(st, key, work=None):
    """Judge a run from its evidence alone. Returns the facts; changes nothing."""
    live = [g for g in st["gates"] if not g.get("removed")]
    if work is None:
        work = work_state(st)
    last = st["reviews"][-1] if st.get("reviews") else None
    target = review_target(st, key, work["hash"])
    current = last if last and signed(last, st["id"], key) and last.get("target") == target else None
    approved = current if current and current.get("verdict") == "approve" else None
    states = [(g["id"], gate_state(st, g, key, approved)) for g in live]
    names = [s for _, s in states]
    unfinished = [g for g, s in states if s not in ("passed", "blocked")]
    # Passed, but not proven on the files as they are now. Only a review runs all checks on one state.
    stale = [g["id"] for g, (_, s) in zip(live, states) if s == "passed" and g.get("kind") != "manual" and (
        work["problem"] or g["evidence"].get("changed") or g["evidence"].get("work") != work["hash"])]
    rejected = bool(last) and signed(last, st["id"], key) and last.get("verdict") == "reject"
    return {
        "states": states, "work": work, "target": target, "approved": bool(approved), "review": current,
        "last_review": last, "unfinished": unfinished, "stale": stale,
        "complete": bool(states) and all(s == "passed" for s in names) and bool(approved) and not stale
        and not work["problem"],
        # After a rejection only a new review can agree that nothing but blocked gates is left.
        "blocked_only": "blocked" in names and not unfinished and not stale and not rejected,
    }


def settle(st, key, work):
    """End a run if its evidence allows it. Returns (new status or None, the facts)."""
    def judge(state):
        ev = evaluate(st, key, state)
        return "done" if ev["complete"] else "blocked" if ev["blocked_only"] else None, ev
    outcome, ev = judge(work)
    if st["status"] not in ("active", "stalled"):
        return None, ev
    if outcome:  # the files may have changed since the caller looked at them
        outcome, ev = judge(work_state(st))
    if outcome:
        st["status"], st["ended_at"] = outcome, now()
        st["waiting"] = None
        event(st, outcome)
        st["report"] = describe(st, ev)  # later changes to the files must not rewrite how the run ended
    return outcome, ev


def is_progress(st, ev, book):
    """True if gates, review verdict or work content reached a state that is new to this book.
    The Stop hook and the watcher keep separate books: st["progress"] and st["watch"]."""
    last = ev["last_review"] or {}
    token = digest([ev["states"], last.get("target"), last.get("verdict"), ev["work"]["hash"]])[:20]
    seen = book.setdefault("seen", [])
    if token in seen:
        return False
    seen.append(token)
    del seen[:-500]
    return True


def stall(st, why):
    st["status"], st["ended_at"], st["waiting"] = "stalled", now(), None
    event(st, "stalled", why=why)


# --- work fingerprint ------------------------------------------------------

def git(cwd, *args, timeout=60):
    env = dict(os.environ, GIT_OPTIONAL_LOCKS="0", LC_ALL="C")
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
        env.pop(name, None)
    return subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false", "-C", cwd] + list(args),
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          env=env, timeout=timeout)


def git_root(cwd):
    try:
        res = git(cwd, "rev-parse", "--show-toplevel")
    except (OSError, subprocess.SubprocessError):
        return None
    return os.fsdecode(res.stdout).rstrip("\n") if res.returncode == 0 else None


def git_head(cwd):
    try:
        res = git(cwd, "rev-parse", "--verify", "-q", "HEAD")
    except (OSError, subprocess.SubprocessError):
        return None
    return res.stdout.decode().strip() if res.returncode == 0 else None


def git_dirty(cwd):
    try:
        res = git(cwd, "status", "--porcelain")
    except (OSError, subprocess.SubprocessError):
        return False
    return res.returncode == 0 and bool(res.stdout.strip())


def untracked(root):
    res = git(root, "ls-files", "-z", "-o", "--exclude-standard")
    if res.returncode or b"could not open directory" in res.stderr:
        raise CeoError("git cannot read all of %s (%s). Make it readable or add it to .gitignore."
                       % (root, shorten(res.stderr.decode("utf-8", "replace"), 300)))
    names = [os.fsdecode(n) for n in res.stdout.split(b"\0") if n]
    return sorted(n for n in names if not SKIP_DIRS.intersection(n.rstrip("/").split("/")))


class _Fingerprint:
    """Content of files, without their times. Beyond the budget, size and change times stand in for the
    content: that can report a change that is none, but does not miss one."""

    def __init__(self):
        self.hash, self.files, self.bytes, self.commits = hashlib.sha256(), 0, 0, []

    def add(self, *parts):
        for part in parts:
            self.hash.update(b"\0%d:" % len(part) + part)

    def file(self, path, label):
        self.files += 1
        if self.files > WALK_LIMIT:
            raise CeoError("more than %d files. %s" % (WALK_LIMIT, WAY_OUT))
        self.add(b"F", os.fsencode(label))
        try:
            info = os.lstat(path)
        except OSError:
            return self.add(b"gone")
        if stat.S_ISLNK(info.st_mode):
            return self.add(b"L", os.fsencode(os.readlink(path)))
        if not stat.S_ISREG(info.st_mode):
            return self.add(b"special")
        self.add(b"X" if info.st_mode & 0o100 else b"-")
        self.bytes += info.st_size
        if self.files <= WALK_MAX_FILES and self.bytes <= WALK_MAX_BYTES:
            with contextlib.suppress(OSError):
                content = hashlib.sha256()
                with open(path, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1 << 20), b""):
                        content.update(chunk)
                return self.add(content.digest())
        self.add(b"meta", repr((info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)).encode())

    def repository(self, root, depth=0):
        if depth > 5:
            raise CeoError("repositories are nested too deeply: %s. %s" % (root, WAY_OUT))
        head = git_head(root)
        self.add(b"G", str(head).encode())
        if head and not depth:
            self.commits.append(head[:12])
        index = git(root, "ls-files", "-s", "-z")
        if index.returncode:
            raise CeoError("git cannot read the index of " + root)
        tracked = [entry.partition(b"\t")[::2] for entry in index.stdout.split(b"\0") if entry]
        if head:
            for args in (["status", "--porcelain=v2", "-z", "--untracked-files=no"],
                         ["diff", "HEAD", "--binary", "--no-ext-diff", "--no-textconv", "--no-color"]):
                res = git(root, *args)
                if res.returncode:
                    raise CeoError("git cannot describe the work tree: " + root)
                self.add(res.stdout)
                if not res.stdout:
                    break  # nothing changed, so there is no difference to show either
        else:
            for _, name in sorted(tracked, key=lambda entry: entry[1]):
                self.file(os.path.join(root, os.fsdecode(name)), os.fsdecode(name))
        nested = [os.fsdecode(name) + "/" for info, name in tracked if info.startswith(b"160000 ")]  # submodules
        for name in sorted(nested) + untracked(root):
            path = os.path.join(root, name)
            if inside(path, home()):
                continue
            if not name.endswith("/"):
                self.file(path, name)
            elif os.path.exists(os.path.join(path, ".git")):
                self.add(b"R", os.fsencode(name))
                self.repository(path, depth + 1)

    def tree(self, root):
        def refuse(exc):
            raise CeoError("directory cannot be read: %s. %s" % (exc.filename, WAY_OUT))
        for base, dirs, files in os.walk(root, onerror=refuse):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS and not inside(os.path.join(base, d), home()))
            for name in sorted(files) + [d for d in dirs if os.path.islink(os.path.join(base, d))]:
                path = os.path.join(base, name)
                self.file(path, os.path.relpath(path, root))


def inside(path, parent):
    path, parent = os.path.realpath(path), os.path.realpath(parent)
    return path == parent or path.startswith(parent + os.sep)


def work_state(st):
    """Fingerprint of every work directory of the run: {"hash", "problem", "commits"}. With a problem (tree too large,
    unreadable, git fails) the state is not fully known and must never pass as done."""
    roots, mark = [], _Fingerprint()
    try:
        for cwd in [st["cwd"]] + [g["cwd"] for g in st["gates"] if g.get("cwd") and not g.get("removed")]:
            root = git_root(cwd)
            entry = (root or os.path.realpath(cwd), bool(root))
            if entry not in roots:
                roots.append(entry)
                mark.add(b"ROOT", os.fsencode(entry[0]))
                (mark.repository if root else mark.tree)(entry[0])
    except (OSError, subprocess.SubprocessError, CeoError) as exc:
        return {"hash": "unavailable", "problem": str(exc), "commits": []}
    return {"hash": mark.hash.hexdigest(), "problem": None, "commits": mark.commits}


# --- processes -------------------------------------------------------------

def clean_env(st=None):
    env = {k: v for k, v in os.environ.items() if k not in SESSION_ENV}
    if st and st.get("config_dir"):
        env["CLAUDE_CONFIG_DIR"] = st["config_dir"]
    return env


def proc_start(pid):
    """A value that identifies this process instance: None if dead, "?" if it cannot be read."""
    if not isinstance(pid, int) or pid <= 0 or os.name == "nt":
        return None
    try:
        with open("/proc/%d/stat" % pid, encoding="utf-8", errors="replace") as fh:
            fields = fh.read().rpartition(")")[2].split()
        if fields[0] in ("Z", "X"):
            return None
        with open("/proc/sys/kernel/random/boot_id", encoding="ascii") as fh:
            return fh.read().strip() + ":" + fields[19]
    except (OSError, IndexError):
        pass
    try:
        out = subprocess.run(["ps", "-o", "stat=,lstart=", "-p", str(pid)], stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=dict(os.environ, LC_ALL="C", TZ="UTC0"), timeout=10)
        parts = out.stdout.decode("utf-8", "replace").split(None, 1)
        if len(parts) == 2:
            return None if parts[0].startswith("Z") else " ".join(parts[1].split())
        if out.returncode == 1 and not out.stderr.strip():
            return None
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return None
    except OSError:
        pass
    return "?"


def identify(pid):
    start = proc_start(pid)
    return {"pid": pid, "start": start} if start else None


def alive(proc):
    if not proc:
        return False
    current = proc_start(proc.get("pid"))
    return current is not None and (current == "?" or proc.get("start") in ("?", current))


def claude_owner():
    """The Claude process that runs us, as far as Claude Code tells its children (CLAUDE_PID)."""
    value = os.environ.get("CLAUDE_PID", "")
    return identify(int(value)) if value.isdigit() else None


def descends_from(pid, ancestor):
    for _ in range(30):
        if pid == ancestor:
            return True
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, timeout=10).stdout.strip()
            pid = int(out)
        except (OSError, ValueError, subprocess.SubprocessError):
            return False
        if pid <= 1:
            return False
    return False


def session_in_use(session, config=None):
    """Second opinion on liveness: Claude's own session files and the process list. Returns a pid or None."""
    folder = os.path.join(config or config_dir(), "sessions")
    with contextlib.suppress(OSError):
        for name in os.listdir(folder):
            if not re.fullmatch(r"[0-9]+\.json", name):
                continue
            try:
                with open(os.path.join(folder, name), encoding="utf-8") as fh:
                    entry = json.load(fh)
                if entry.get("sessionId") == session and proc_start(entry.get("pid")):
                    return entry["pid"]
            except (OSError, ValueError, AttributeError):
                continue
    with contextlib.suppress(OSError, subprocess.SubprocessError):
        out = subprocess.run(["ps", "-axww", "-o", "pid=,args="], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, timeout=15).stdout.decode("utf-8", "replace")
        pattern = re.compile(r"(?:^|\s)(?:--resume|-r|--session-id)[= ]" + re.escape(session) + r"(?:\s|$)")
        for line in out.splitlines():
            pid, _, args = line.strip().partition(" ")
            if pid.isdigit() and int(pid) != os.getpid() and pattern.search(args):
                return int(pid)
    return None


def kill_group(proc, grace=5.0):
    """Stop a child we started ourselves and everything it started in its process group.
    The first signal is polite, unless grace is 0. The last one also reaches what outlived the child."""
    if os.name == "nt":
        proc.kill()
    else:
        for sig in (signal.SIGTERM, signal.SIGKILL) if grace else (signal.SIGKILL,):
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(proc.pid, sig)
            if sig == signal.SIGTERM:
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=grace)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=5)


def run_check(run_id, gate_id, key, config):
    """Run a gate's check command ourselves and record signed evidence. Returns the evidence."""
    folder = private_dir(os.path.join(run_dir(run_id), "checks"))
    timeout = find_gate(load(run_id), gate_id).get("timeout") or config["check_timeout_seconds"]
    # One at a time: otherwise a check would be blamed for files that another one changed.
    with lock(os.path.join(folder, "lock"), timeout + 60):
        st = load(run_id)
        gate = find_gate(st, gate_id)
        if gate.get("kind") == "manual":
            raise CeoError("gate %s is manual; only a review can confirm it" % gate_id)
        before, begun, note = work_state(st), now(), None
        fd, log = tempfile.mkstemp(prefix=".tmp-", dir=folder)  # a file of its own for every run
        with os.fdopen(fd, "wb") as out:
            try:
                proc = subprocess.Popen(gate["check"], shell=True, cwd=gate.get("cwd") or st["cwd"],
                                        stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                                        env=clean_env(), start_new_session=os.name != "nt")
                try:
                    code = proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    kill_group(proc)
                    code, note = 124, "timed out after %s s" % timeout
                except BaseException:
                    kill_group(proc)
                    raise
            except OSError as exc:
                code, note = 127, "could not start: %s" % exc
        after = work_state(st)
        evidence = {"gate_def": digest(gate_def(gate)), "exit": code, "note": note, "at": stamp(),
                    "seconds": round(now() - begun, 1), "tail": read_tail(log), "work": after["hash"],
                    "changed": before["hash"] != after["hash"]}
        evidence["sig"] = sign(evidence, run_id, key)
        os.replace(log, os.path.join(folder, gate_id + ".log"))
        with edit(run_id) as st:
            current = find_gate(st, gate_id)
            if digest(gate_def(current)) != evidence["gate_def"]:
                raise CeoError("gate %s changed while its check was running; run it again" % gate_id)
            current["evidence"] = evidence
            if code == 0 and current.get("blocked"):
                current.setdefault("history", []).append({"at": stamp(), "unblocked": current.pop("blocked"),
                                                          "why": "check passed"})
            event(st, "check", gate=gate_id, exit=code)
    return evidence


# --- text ------------------------------------------------------------------

def shorten(text, limit):
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def describe(st, ev):
    """Human-readable report. Never calls a run finished unless its evidence says so."""
    verdicts = {"done": "DONE", "blocked": "BLOCKED (not finished; needs you)",
                "stalled": "STALLED (not finished)", "stopped": "STOPPED by the user (not finished)",
                "active": "ACTIVE (not finished)", "planning": "PLANNING (not started)"}
    lines = ["CEO run %s: %s" % (st["id"], verdicts.get(st["status"], st["status"])),
             "Task: " + shorten(st["task"], 400)]
    lines += ["Added: " + shorten(a["text"], 300) for a in st["amendments"]]
    states = dict(ev["states"])
    lines.append("Gates:" if st["gates"] else "Gates: none yet")
    for g in st["gates"]:
        state = states.get(g["id"], "removed")
        lines.append("  [%s] %s: %s" % (state, g["id"], shorten(g["outcome"], 200)))
        if state == "blocked":
            lines.append("      reason: %s | needs: %s" % (g["blocked"]["reason"], g["blocked"]["needs"]))
        elif state == "removed":
            lines.append("      removed because: " + g["removed"]["reason"])
        elif state == "failed":
            lines.append("      exit %s: %s" % (g["evidence"]["exit"],
                                                g["evidence"]["note"] or shorten(g["evidence"]["tail"][-300:], 300)))
        if g.get("history"):
            lines.append("      changed %d time(s) since it was added" % len(g["history"]))
    last = ev["last_review"]
    if not last:
        lines.append("Review: none")
    else:
        note = "" if ev["review"] else " (VOID: something changed since, or the record is not genuine)"
        if last.get("independent") is False:
            note += " (NOT INDEPENDENT: %s also worked on this run; no other reviewer answered)" % last.get("provider")
        lines.append("Review: %s by %s%s" % (last.get("verdict"), last.get("provider"), note))
        lines += ["  - " + shorten(finding_text(f), 400) for f in last.get("findings", [])]
    if st["decisions"]:
        lines.append("Decisions:")
        lines += ["  - %s (%s)" % (shorten(d["what"], 200), shorten(d["why"], 200)) for d in st["decisions"]]
    if st["status"] == "done":
        lines.append("Applies to exactly this state of the files: " + ", ".join(
            ["fingerprint " + ev["work"]["hash"][:16]] + ["commit " + c for c in ev["work"]["commits"]]))
    if ev["work"]["problem"]:
        lines.append("Cannot be finished like this, the state of the files is not fully known: " + ev["work"]["problem"])
    if st.get("limit") and st["status"] == "active":
        lines.append("Usage limit: waiting until " + stamp(st["limit"]["until"]))
    if st.get("waiting"):
        lines.append("Waiting since %s for background work: %s" % (st["waiting"]["since"],
                                                                 ", ".join(st["waiting"]["tasks"])))
    if st["status"] == "stalled":
        lines.append("Stalled: " + next((e.get("why", "") for e in reversed(st["events"])
                                         if e["event"] == "stalled"), ""))
    if st.get("no_handoff"):
        lines.append("Claude only: this run is never sent to another provider.")
    return "\n".join(lines)


def report(st, key):
    """Current report for an open run, the frozen one for a run that has ended on its evidence."""
    if st["status"] in ("done", "blocked") and st.get("report"):
        return "%s\n(as of %s)" % (st["report"], stamp(st["ended_at"]))
    return describe(st, evaluate(st, key))


def finding_text(finding):
    if not isinstance(finding, dict):
        return str(finding)
    where = " ".join(str(finding[k]) for k in ("gate", "file") if finding.get(k))
    return ("%s %s: %s" % (finding.get("severity") or "finding", where, finding.get("detail", ""))).replace(" :", ":")

"""Shared test setup: everything happens in a throwaway directory with its own HOME."""

import contextlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import uuid
from unittest import mock

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(REPO, "skills", "ceo", "scripts")
sys.path.insert(0, SCRIPTS)

import ceo  # noqa: E402
import ceo_agents as agents  # noqa: E402,F401
import ceo_core as core  # noqa: E402
import ceo_hook as hook  # noqa: E402

FAKE = '''#!%(python)s
"""Stand-in for claude, codex or gemini. FAKE_<NAME> holds comma-separated behaviours, used in turn."""
import json, os, re, subprocess, sys, time
name = os.path.basename(sys.argv[0])
box = os.environ["FAKE_BOX"]
calls = os.path.join(box, name + ".calls")
with open(calls, "a") as fh:
    fh.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(), "pid": os.getpid(),
                         "claude_env": sorted(k for k in os.environ if k.startswith("CLAUDE"))}) + "\\n")
count = sum(1 for _ in open(calls))
modes = os.environ.get("FAKE_" + name.upper(), "approve").split(",")
mode = modes[min(count, len(modes)) - 1]
prompt = sys.stdin.read()
with open(os.path.join(box, "%%s.prompt.%%d" %% (name, count)), "w") as fh:
    fh.write(prompt)

def answer(text, error=False):
    if "-o" in sys.argv:
        open(sys.argv[sys.argv.index("-o") + 1], "w").write(text)
    elif "stream-json" in sys.argv or "json" in sys.argv:
        print(json.dumps({"type": "result", "subtype": "success", "is_error": error, "result": text,
                          "api_error_status": 429 if error else None}))
    else:
        print(text)

ident = re.search(r'"(review_id|handoff_id)": "([0-9a-f]+)"', prompt)
if mode in ("approve", "reject", "confirm"):
    body = {"review_id": ident.group(2), "verdict": "reject" if mode == "reject" else "approve",
            "manual_confirmed": re.findall(r'"id": "(g[0-9]+)"', prompt) if mode == "confirm" else [],
            "findings": [{"severity": "high", "detail": "FINDING"}] if mode == "reject" else []}
    answer("Verdict follows. {not json}\\n" + json.dumps(body))
elif mode == "touch-approve":  # a reviewer that breaks the read-only rule
    open("sneaky.txt", "w").write("x")
    answer(json.dumps({"review_id": ident.group(2), "verdict": "approve", "manual_confirmed": [], "findings": []}))
elif mode == "no-schema":  # right id and verdict, but not the agreed structure
    answer(json.dumps({"review_id": ident.group(2), "verdict": "approve", "findings": "none"}))
elif mode == "confidential-fail":  # the user marks the run as Claude only while this provider is busy
    subprocess.run([sys.executable, os.environ["FAKE_CEO"], "no-handoff", "--session", os.environ["FAKE_SESSION"]],
                   check=True, stdout=subprocess.DEVNULL)
    sys.exit(1)
elif mode == "work":  # does the job
    open("done.txt", "w").write("done")
    if ident:
        answer(json.dumps({"handoff_id": ident.group(2), "summary": "did it",
                           "decisions": [{"what": "used " + name, "why": "limit"}], "blocked": []}))
    else:
        answer("ok")
elif mode == "finish":  # does the job and proves it, like a continued Claude session would
    open("done.txt", "w").write("done")
    session = sys.argv[sys.argv.index("--resume") + 1]
    for step in (["check"], ["review"]):
        subprocess.run([sys.executable, os.environ["FAKE_CEO"], *step, "--session", session], check=True,
                       stdout=subprocess.DEVNULL)
    answer("ok")
elif mode == "partial":
    open("part-%%d.txt" %% count, "w").write("x")
    os.kill(os.getpid(), 9)
elif mode == "crash":
    os.kill(os.getpid(), 9)
elif mode == "limit":
    print(json.dumps({"type": "rate_limit_event", "rate_limit_info": {
        "status": "rejected", "resetsAt": float(os.environ.get("FAKE_RESET", "0")), "rateLimitType": "five_hour"}}))
    answer("You've hit your session limit", error=True)
    sys.exit(1)
elif mode == "fail":
    sys.stderr.write("usage limit reached")
    sys.exit(1)
elif mode == "garbage":
    answer("Looks good to me, approve!")
elif mode == "hang":
    time.sleep(30)
elif mode == "idle":
    answer("nothing to do")
'''


class Case(unittest.TestCase):
    """Temporary home, project, fake programs and a clock the test controls."""

    def setUp(self):
        self.session = str(uuid.uuid4())  # unique, because the watcher looks at the real process list
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="ceo-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.project = self.mkdir("project")
        self.box = self.mkdir("box")
        bin_dir = self.mkdir("bin")
        for name in ("claude", "codex", "gemini"):
            path = os.path.join(bin_dir, name)
            with open(path, "w") as fh:
                fh.write(FAKE % {"python": sys.executable})
            os.chmod(path, 0o755)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "CEO_", "FAKE_", "GIT_"))}
        env.update(HOME=self.mkdir("home"), CLAUDE_CONFIG_DIR=self.mkdir("claude"), FAKE_BOX=self.box,
                   CEO_HOME=os.path.join(self.tmp, "ceo"), FAKE_CEO=os.path.join(SCRIPTS, "ceo.py"),
                   PATH=bin_dir + os.pathsep + os.environ["PATH"], GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_CONFIG_NOSYSTEM="1", PYTHONDONTWRITEBYTECODE="1")
        patcher = mock.patch.dict(os.environ, env, clear=True)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.clock = 1_800_000_000.0
        patcher = mock.patch.object(core, "now", lambda: self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)

    def mkdir(self, name):
        path = os.path.join(self.tmp, name)
        os.makedirs(path, exist_ok=True)
        return path

    def write(self, name, text="x"):
        path = os.path.join(self.project, name)
        with open(path, "w") as fh:
            fh.write(text)
        return path

    def git(self, *args):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
                              cwd=self.project, check=True, stdout=subprocess.PIPE).stdout.decode()

    def init_git(self):
        self.git("init", "-q")
        self.write("base.txt", "base")
        self.git("add", ".")
        self.git("commit", "-qm", "base")

    def config(self, **values):
        core.ensure_home()
        with open(os.path.join(core.home(), "config.json"), "w") as fh:
            json.dump(values, fh)

    def ceo(self, *args, code=0):
        """Run the CLI in this process. Returns its combined output."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            result = ceo.main(list(args) if "--session" in args or "--run" in args
                              else list(args) + ["--session", self.session])
        self.assertEqual(result, code, out.getvalue())
        return out.getvalue()

    def start(self, *flags, task="Build the thing"):
        self.ceo("start", "--cwd", self.project, *flags, task)
        return core.run_for_session(self.session)

    def gate(self, check="test -f done.txt", outcome="done.txt exists"):
        return self.ceo("gate", "add", "--outcome", outcome, "--check", check).split()[0]

    def state(self, run_id=None):
        return core.load(run_id or core.run_for_session(self.session))

    def fire(self, event="Stop", **payload):
        payload.setdefault("session_id", self.session)
        payload.setdefault("cwd", self.project)
        return hook.handle(dict(payload, hook_event_name=event))

    def calls(self, name):
        path = os.path.join(self.box, name + ".calls")
        if not os.path.exists(path):
            return []
        with open(path) as fh:
            return [json.loads(line) for line in fh]

    def prompt(self, name, number=1):
        with open(os.path.join(self.box, "%s.prompt.%d" % (name, number))) as fh:
            return fh.read()


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)

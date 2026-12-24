import os
import subprocess
import sys
import tempfile
import time
import unittest

from helpers import core

CHILD = ("import signal, sys, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); "
         "open(sys.argv[1], 'w').write('x'); time.sleep(60)")
LEADER = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', %r, sys.argv[1]]); time.sleep(60)" % CHILD


@unittest.skipIf(os.name == "nt", "process groups are POSIX")
class KillGroup(unittest.TestCase):
    def test_nothing_outlives_the_group(self):
        for grace in (5.0, 0):
            with self.subTest(grace=grace), tempfile.TemporaryDirectory() as folder:
                ready = os.path.join(folder, "ready")
                proc = subprocess.Popen([sys.executable, "-c", LEADER, ready], start_new_session=True)
                self.until(lambda: os.path.exists(ready))
                core.kill_group(proc, grace)
                self.assertIsNotNone(proc.poll())
                self.until(lambda: not self.alive(proc.pid))

    def until(self, condition, seconds=10):
        end = time.monotonic() + seconds
        while not condition():
            self.assertLess(time.monotonic(), end, "a process of the group is still alive")
            time.sleep(0.02)

    @staticmethod
    def alive(group):
        out = subprocess.run(["ps", "-axo", "pgid=,stat="], stdout=subprocess.PIPE, universal_newlines=True).stdout
        return any(int(g) == group and not s.startswith("Z") for g, s in (line.split()[:2] for line in out.splitlines()))


if __name__ == "__main__":
    unittest.main()

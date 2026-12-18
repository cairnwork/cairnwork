"""A test SIGKILLs a process that is still forking (a crashed driver): what it started in the
gap between the guard's look at the family and the kill is orphaned unseen, and the sweep that
later kills it was refused as a stranger (CI flake of test_sigkill_during_p2p_*). The guard now
stops the family before it looks. Real processes, but only ones this test starts."""

import os
import signal
import subprocess
import sys
import time
import uuid

import kill_guard
from kill_guard import Guard

FORKER = (
    "import subprocess, sys, time\n"
    "while True:\n"
    "    subprocess.Popen(['sleep', sys.argv[1]])\n"
    "    time.sleep(0.005)\n"
)


def _pgrep(tag: str) -> list[int]:
    out = subprocess.run(["pgrep", "-f", f"sleep {tag}"], capture_output=True, text=True).stdout
    return [int(p) for p in out.split()]


def test_children_forked_while_the_guard_looks_are_still_the_tests_own(monkeypatch):
    tag = f"31.{uuid.uuid4().int % 10**6}"
    guard = Guard(kill_guard.REAL_KILL, os.killpg)
    real_look = Guard._look

    def slow_look(self):
        table = real_look(self)
        time.sleep(0.3)  # a busy runner: ps takes a while, and the child keeps forking
        return table

    monkeypatch.setattr(Guard, "_look", slow_look)
    child = subprocess.Popen([sys.executable, "-c", FORKER, tag])
    guard.started.append(child)
    try:
        deadline = time.monotonic() + 10
        while not _pgrep(tag) and time.monotonic() < deadline:
            time.sleep(0.02)
        guard.kill(child.pid, signal.SIGKILL)
        child.wait()
        monkeypatch.undo()
        refused = []
        for pid in _pgrep(tag):
            try:
                guard.kill(pid, signal.SIGKILL)
            except kill_guard.KillGuardError:
                refused.append(pid)
        assert refused == []
    finally:
        for pid in _pgrep(tag):
            try:
                kill_guard.REAL_KILL(pid, signal.SIGKILL)
            except OSError:
                pass
        child.kill()

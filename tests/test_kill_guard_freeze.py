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
import pytest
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


def _state(pid: int) -> str:
    out = subprocess.run(["ps", "-o", "stat=", "-p", str(pid)], capture_output=True, text=True)
    return out.stdout.strip()


def _family(tag: str):
    """A recorded child that has a ``sleep`` below it, and the guard that has recorded it."""
    guard = Guard(kill_guard.REAL_KILL, os.killpg)
    child = subprocess.Popen(
        [
            sys.executable,
            "-c",
            f"import subprocess,time; subprocess.Popen(['sleep','{tag}']); time.sleep(60)",
        ]
    )
    guard.started.append(child)
    deadline = time.monotonic() + 10
    while not _pgrep(tag) and time.monotonic() < deadline:
        time.sleep(0.02)
    return guard, child


def _cleanup(tag, child):
    for pid in _pgrep(tag):
        try:
            kill_guard.REAL_KILL(pid, signal.SIGKILL)
        except OSError:
            pass
    child.kill()
    child.wait()


def test_a_killed_family_is_not_left_stopped():
    tag = f"33.{uuid.uuid4().int % 10**6}"
    guard, child = _family(tag)
    try:
        (grandchild,) = _pgrep(tag)
        guard.kill(child.pid, signal.SIGKILL)
        child.wait()
        deadline = time.monotonic() + 5
        while "T" in _state(grandchild) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert "T" not in _state(grandchild)
    finally:
        _cleanup(tag, child)


def test_an_interrupted_freeze_releases_what_it_stopped(monkeypatch):
    tag = f"33.{uuid.uuid4().int % 10**6}"
    guard, child = _family(tag)
    real_look, looks = Guard._look, []

    def look(self):
        looks.append(1)
        if len(looks) == 2:
            raise RuntimeError("interrupted mid-freeze")
        return real_look(self)

    try:
        (grandchild,) = _pgrep(tag)
        monkeypatch.setattr(Guard, "_look", look)
        with pytest.raises(RuntimeError):
            guard.kill(child.pid, signal.SIGKILL)
        monkeypatch.undo()
        deadline = time.monotonic() + 5
        while (
            "T" in _state(grandchild) or "T" in _state(child.pid)
        ) and time.monotonic() < deadline:
            time.sleep(0.02)
        assert "T" not in _state(grandchild)
        assert "T" not in _state(child.pid)
    finally:
        _cleanup(tag, child)


def _recording_guard(monkeypatch, live_pid):
    sent = []
    guard = Guard(lambda p, s: sent.append((p, s)), os.killpg)
    monkeypatch.setattr(Guard, "_live_started", lambda self: {live_pid})
    monkeypatch.setattr(
        Guard, "_look", lambda self: {os.getpid(): (1, 1), live_pid: (os.getpid(), 1)}
    )
    return guard, sent


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGINT, signal.SIGHUP, signal.SIGSTOP, 0])
def test_only_sigkill_of_a_live_child_freezes(monkeypatch, sig):
    guard, sent = _recording_guard(monkeypatch, 987654)
    guard.kill(987654, sig)
    assert sent == [(987654, sig)]


def test_a_pid_that_is_not_a_live_child_is_not_frozen(monkeypatch):
    guard, sent = _recording_guard(monkeypatch, 987654)
    guard.kill(987655, signal.SIGKILL)  # not in the fake table: gone, the real call decides
    assert sent == [(987655, signal.SIGKILL)]


def test_sigkill_of_a_live_child_stops_it_then_kills_it(monkeypatch):
    guard, sent = _recording_guard(monkeypatch, 987654)
    guard.kill(987654, signal.SIGKILL)
    assert sent == [(987654, signal.SIGSTOP), (987654, signal.SIGKILL)]

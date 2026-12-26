"""One group signal can miss a member that is being forked, so a run ends only when its process
group is known empty. The missed signal is simulated: the first one reaches the leader alone."""

from __future__ import annotations

import ctypes
import os
import signal
import subprocess
import sys
import time

import pytest

from cairnwork import child_run, confined, safe_kill

_FORKS = (
    "import subprocess, sys, time; "
    "p = subprocess.Popen([sys.executable, '-S', '-c', 'import time; time.sleep(60)']); "
    "open({path!r}, 'w').write(str(p.pid)); time.sleep(60)"
)


def _gone(pid: int) -> bool:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.02)
    return False


@pytest.mark.parametrize("ending", ["thread", "interrupt", "timeout"])
def test_a_grandchild_that_misses_the_first_kill_is_still_killed(tmp_path, monkeypatch, ending):
    pidfile = tmp_path / "pid"
    real, missed = os.killpg, []

    def misses_the_newborn(group: int, sig: int) -> None:
        if sig == signal.SIGKILL and not missed:
            missed.append(group)
            os.kill(group, sig)  # the leader alone: the newborn was not in the group's list yet
            return
        real(group, sig)

    def after_the_fork(error: BaseException):
        deadline = time.monotonic() + 30
        while not (pidfile.exists() and pidfile.read_text()):
            assert time.monotonic() < deadline, "the child never forked"
            time.sleep(0.01)
        if ending == "timeout":
            child_run._kill_child_group(int(started[-1].pid))
            return True, False, False
        raise error

    started: list = []
    popen = child_run.subprocess.Popen

    def spy(*args, **kwargs):
        started.append(popen(*args, **kwargs))
        return started[-1]

    monkeypatch.setattr(child_run.subprocess, "Popen", spy)
    monkeypatch.setattr(child_run.os, "killpg", misses_the_newborn)
    argv = [sys.executable, "-S", "-c", _FORKS.format(path=str(pidfile))]
    if ending == "thread":
        no_thread = RuntimeError("cannot start thread")
        monkeypatch.setattr(child_run.threading, "Thread", lambda **_: after_the_fork(no_thread))
        assert child_run.run_child(argv, b"", timeout=30, output_cap=100) == (b"", False, 1)
    else:
        monkeypatch.setattr(child_run, "_wait", lambda *_: after_the_fork(KeyboardInterrupt()))
        if ending == "interrupt":
            with pytest.raises(KeyboardInterrupt):
                child_run.run_child(argv, b"", timeout=30, output_cap=100)
        else:
            assert child_run.run_child(argv, b"", timeout=30, output_cap=100)[1] is True
    grandchild = int(pidfile.read_text())
    try:
        assert missed and _gone(grandchild), "the grandchild survived run_child"
    finally:
        try:
            os.kill(grandchild, signal.SIGKILL)
        except ProcessLookupError:
            pass


def _execute(tmp_path, code: str):
    run = tmp_path / "run"
    run.mkdir()
    env = {**os.environ, confined.RUN_TOKEN_VAR: f"groupend{os.getpid()}"}
    argv = [sys.executable, "-S", "-c", code]
    roots = (str(tmp_path.resolve()),)
    return confined.execute(argv, run.resolve(), env, 30, tmp_path / "log", scope_roots=roots)


_LEAVES_ONE = (
    "import subprocess, sys; n = subprocess.DEVNULL; "
    "p = subprocess.Popen([sys.executable, '-S', '-c', 'import time; time.sleep(60)'],"
    " stdout=n, stderr=n); open({path!r}, 'w').write(str(p.pid))"
)


def test_a_confined_run_ends_a_member_that_missed_the_kill(tmp_path, monkeypatch):
    pidfile = tmp_path / "pid"
    monkeypatch.setattr(confined, "_kill_group", lambda _pgid: True)  # sent, and missed it
    rc, timed_out, survivors = _execute(tmp_path, _LEAVES_ONE.format(path=str(pidfile)))
    left = int(pidfile.read_text())
    try:
        assert (rc, timed_out, int(survivors)) == (0, False, 0)
        assert _gone(left), "a member of the run's group is still running, reported as none"
    finally:
        try:
            os.kill(left, signal.SIGKILL)
        except ProcessLookupError:
            pass


def test_a_confined_run_whose_group_never_ends_is_not_clean(tmp_path, monkeypatch):
    monkeypatch.setattr(confined, "end_group", lambda _pgid: False)
    _rc, _timed_out, survivors = _execute(tmp_path, "pass")
    assert int(survivors) == 1 and "group still running" in survivors.reasons


@pytest.mark.parametrize("answers", [[PermissionError], [None, None], [None, PermissionError]])
def test_end_group_asks_again_until_the_group_is_gone(monkeypatch, answers):
    left = [*answers, ProcessLookupError]
    sent = []

    def killpg(group: int, sig: int) -> None:
        sent.append((group, sig))
        answer = left.pop(0)
        if answer is not None:
            raise answer

    monkeypatch.setattr(safe_kill.os, "killpg", killpg)
    assert safe_kill.end_group(4242) is True
    assert sent == [(4242, signal.SIGKILL)] * (len(answers) + 1)


@pytest.mark.parametrize("answer", [None, PermissionError])
def test_end_group_gives_up_at_its_deadline_and_says_so(monkeypatch, answer):
    def killpg(_group: int, _sig: int) -> None:
        if answer is not None:
            raise answer

    monkeypatch.setattr(safe_kill.os, "killpg", killpg)
    monkeypatch.setattr(safe_kill, "END_SECONDS", 0.05)
    assert safe_kill.end_group(4242) is False


@pytest.mark.parametrize("group", [0, 1, -5, "own"])
def test_end_group_never_signals_a_group_that_is_not_a_childs(monkeypatch, group):
    sent = []
    monkeypatch.setattr(safe_kill.os, "killpg", lambda *a: sent.append(a))
    assert safe_kill.end_group(os.getpgrp() if group == "own" else group) is False
    assert sent == []


@pytest.fixture
def unreaped_group():
    """A group whose leader is reaped and whose one other member is ours to reap, as orphans are
    for the first process of a container."""
    libc = ctypes.CDLL(None, use_errno=True)
    assert libc.prctl(36, 1, 0, 0, 0) == 0  # PR_SET_CHILD_SUBREAPER
    code = (
        "import subprocess, sys; p = subprocess.Popen([sys.executable, '-S', '-c',"
        " 'import time; time.sleep(60)'], stdout=subprocess.DEVNULL); print(p.pid)"
    )
    leader = subprocess.Popen(
        [sys.executable, "-S", "-c", code], stdout=subprocess.PIPE, start_new_session=True
    )
    member = int(leader.communicate()[0])
    try:
        yield leader.pid, member
    finally:
        libc.prctl(36, 0, 0, 0, 0)
        os.kill(member, signal.SIGKILL)
        os.waitpid(member, 0)


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc and prctl are Linux")
def test_a_group_with_only_dead_unreaped_members_is_gone(unreaped_group):
    group, _member = unreaped_group
    started = time.monotonic()
    assert safe_kill.end_group(group) is True
    assert time.monotonic() - started < safe_kill.END_SECONDS


@pytest.mark.skipif(not sys.platform.startswith("linux"), reason="/proc and prctl are Linux")
def test_a_group_with_a_live_member_is_not_gone(unreaped_group, monkeypatch):
    group, member = unreaped_group
    monkeypatch.setattr(safe_kill, "END_SECONDS", 0.2)
    monkeypatch.setattr(safe_kill.os, "killpg", lambda *_a: None)  # the signal never arrives
    assert safe_kill.end_group(group) is False
    os.kill(member, 0)

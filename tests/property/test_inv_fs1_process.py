# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: FS-001 child_run.py:77-80,154-160; FS-002 safe_kill.py:15-25; FS-003 child_run.py:154-160; FS-004 child_run.py:72-74
"""Process safety invariants exercised with bounded helper processes (wall-clock timeouts in
run_child itself; any leftover group is killed by killpg in the test). Counterexample search only."""

import os
import signal
import subprocess
import sys

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import group_gone, reap_children  # noqa: F401

from cairnwork import child_run, safe_kill


@given(pgid=st.integers(min_value=-20, max_value=20))
def test_fs_002_safe_killpg_never_signals_protected_groups(monkeypatch, pgid):
    """FS-002: unsafe process groups are never signalled; safe_kill.py:15-25."""
    calls = []
    monkeypatch.setattr(safe_kill.os, "getpgrp", lambda: 7)
    monkeypatch.setattr(safe_kill.os, "killpg", lambda group, sig: calls.append((group, sig)))
    result = safe_kill.safe_killpg(pgid, signal.SIGKILL)
    assert (
        (not result and not calls)
        if pgid <= 1 or pgid == 7
        else (result and calls == [(pgid, signal.SIGKILL)])
    )


@given(extra=st.integers(min_value=1, max_value=40))
def test_fs_003_child_group_killer_refuses_non_child_groups(monkeypatch, extra):
    """FS-003: child cleanup refuses zero, one, negative and own process groups; child_run.py:154-160."""
    calls = []
    own = os.getpgrp()
    monkeypatch.setattr(child_run.os, "getpgrp", lambda: own)
    monkeypatch.setattr(child_run.os, "killpg", lambda group, sig: calls.append((group, sig)))
    for group in (0, 1, -extra, own):
        child_run._kill_child_group(group)
    assert calls == []


@settings(max_examples=10)
@given(size=st.integers(min_value=1, max_value=256))
def test_fs_004_oversized_child_output_is_never_returned_as_success(size):
    """FS-004: output over cap returns empty output and failure; child_run.py:72-74."""
    result = child_run.run_child(
        [sys.executable, "-I", "-S", "-c", f"import sys;sys.stdout.write('x'*{size})"],
        b"",
        timeout=10,
        output_cap=size - 1,
    )
    assert result == (b"", False, 1)


@pytest.fixture
def popen_spy(monkeypatch):
    """Record every Popen started through child_run so the test knows the group id."""
    started = []
    real = subprocess.Popen

    def spy(*args, **kwargs):
        proc = real(*args, **kwargs)
        argv = args[0] if args else kwargs.get("args")
        if (
            isinstance(argv, (list, tuple)) and argv and argv[0] == sys.executable
        ):  # not the ps probes
            started.append(proc)
        return proc

    monkeypatch.setattr(child_run.subprocess, "Popen", spy)
    yield started
    for proc in started:  # test-side safety net
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


_GRANDCHILD = (
    "import subprocess,sys,time;subprocess.Popen([sys.executable,'-S','-c','import time;time.sleep(60)']);"
    "sys.stdout.write('x'*{n});sys.stdout.flush();time.sleep({s})"
)


@settings(max_examples=5)
@given(
    mode=st.sampled_from(
        ["timeout", "grandchild_timeout", "bigout", "reader_error", "wait_raises"]
    ),
    out=st.integers(0, 200_000),
)
def test_fs_001_every_exit_path_kills_and_reaps_the_group(popen_spy, mode, out):
    """FS-001: after run_child returns or raises (timeout, grandchild, oversize output, internal
    error) the whole process group is gone and the leader is reaped; child_run.py:77-80,154-160."""
    argv = [sys.executable, "-S", "-c", _GRANDCHILD.format(n=out, s=30)]
    kwargs = dict(timeout=0.6, output_cap=100)
    if mode == "timeout":
        argv = [sys.executable, "-S", "-c", "import time;time.sleep(30)"]
    elif mode == "bigout":
        kwargs = dict(timeout=10, output_cap=50)
        argv = [sys.executable, "-S", "-c", _GRANDCHILD.format(n=60_000, s=30)]
        kwargs["timeout"] = 1.5
    with (
        pytest.MonkeyPatch.context() as mp
    ):  # per example: the fixture monkeypatch would leak across examples
        if mode == "wait_raises":
            mp.setattr(child_run, "_wait", lambda *a: (_ for _ in ()).throw(KeyboardInterrupt()))
            with pytest.raises(KeyboardInterrupt):
                child_run.run_child(argv, b"", **kwargs)
        elif mode == "reader_error":
            mp.setattr(
                child_run.threading,
                "Thread",
                lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cannot start thread")),
            )
            assert child_run.run_child(argv, b"", **kwargs) == (b"", False, 1)
        else:
            child_run.run_child(argv, b"", **kwargs)
    proc = popen_spy[-1]
    assert proc.returncode is not None, "leader not reaped"
    assert group_gone(proc.pid, 3.0), "process group survived run_child"

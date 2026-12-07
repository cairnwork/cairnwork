# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: FS-012 src/cairnwork/proc_wait.py:23-44; FS-013 cleanup_sweep.py:24-32; FS-014 cleanup_sweep.py:42-66.
"""proc_wait / cleanup_sweep invariants. Counterexample search only."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import reap_children  # noqa: F401

from cairnwork import cleanup_sweep
from cairnwork.confined import Sweep
from cairnwork.proc_wait import wait_exited_unreaped


@settings(max_examples=6)
@given(delay=st.floats(min_value=0.0, max_value=0.15, allow_nan=False, allow_infinity=False))
def test_fs_012_wait_does_not_reap_exited_child(delay):
    """FS-012: wait_exited_unreaped observes the exit but leaves the zombie: the pid (and its
    group id) still exists and waitpid still returns its status; proc_wait.py:23-44."""
    child = subprocess.Popen(
        [sys.executable, "-S", "-c", f"import time;time.sleep({delay})"], start_new_session=True
    )
    try:
        assert wait_exited_unreaped(child.pid, 10)
        os.kill(child.pid, 0)  # still there: a zombie until reaped (group id still reserved)
        waited, status = os.waitpid(child.pid, os.WNOHANG)
        assert waited == child.pid and os.WIFEXITED(status)
    finally:
        try:
            os.killpg(child.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            os.waitpid(child.pid, 0)
        except ChildProcessError:
            pass


def test_fs_012b_wait_times_out_on_a_live_child():
    """FS-012: a live child is not reported as exited and is not reaped; proc_wait.py:23-44."""
    child = subprocess.Popen(
        [sys.executable, "-S", "-c", "import time;time.sleep(30)"], start_new_session=True
    )
    try:
        started = time.monotonic()
        assert not wait_exited_unreaped(child.pid, 0.2)
        assert 0.15 < time.monotonic() - started < 3
        assert child.poll() is None
    finally:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=10)


@given(user=st.one_of(st.none(), st.text(min_size=0, max_size=10)))
def test_fs_013_owner_account_is_never_reported_as_other_user(monkeypatch, user):
    """FS-013: own uid and invalid accounts map to no other-user scan; cleanup_sweep.py:24-32."""
    monkeypatch.setattr(cleanup_sweep.confined, "_account_uid", lambda _: os.getuid())
    account = type("Account", (), {"user": user})()
    assert cleanup_sweep.user_of(account) is None


@given(user=st.text(min_size=1, max_size=8), uid=st.one_of(st.none(), st.integers(0, 3)))
def test_fs_013b_other_uid_is_reported_only_when_it_is_really_another_user(monkeypatch, user, uid):
    """FS-013: a user is returned iff its uid resolves and differs from the owner's; cleanup_sweep.py:24-32."""
    monkeypatch.setattr(cleanup_sweep.confined, "_account_uid", lambda _: uid)
    got = cleanup_sweep.user_of(type("Account", (), {"user": user})())
    assert got == (user if uid is not None and uid != os.getuid() else None)
    assert cleanup_sweep.user_of(object()) is None


_SW = st.builds(
    Sweep,
    listed=st.booleans(),
    killed=st.integers(0, 4),
    denied=st.integers(0, 2),
    unreadable=st.integers(0, 2),
    account=st.integers(0, 2),
    restricted=st.sampled_from(["", "hidepid"]),
    vanished=st.integers(0, 2),
    unconfirmed=st.booleans(),
)


@given(a=_SW, b=_SW)
def test_fs_014_merged_sweep_is_unclean_if_either_is_unclean(a, b):
    """FS-014: merging account sweeps keeps every unclean signal: counts add, listed/restricted/
    unconfirmed combine conservatively, and the merge is gone only if both are gone;
    cleanup_sweep.py:42-66."""
    m = cleanup_sweep.merged(a, b)
    assert m.listed == (a.listed and b.listed)
    assert m.killed == a.killed + b.killed and m.vanished == a.vanished + b.vanished
    assert m.unconfirmed == (a.unconfirmed or b.unconfirmed)
    assert bool(m.restricted) == bool(a.restricted or b.restricted)
    if not a.gone or not b.gone:
        assert not m.gone
    if m.gone:
        assert a.gone and b.gone

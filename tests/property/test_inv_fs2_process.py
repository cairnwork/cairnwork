# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: FS-005 src/cairnwork/child_run.py:105-143; FS-006 confined.py:48; FS-007 confined.py:75-86; FS-008 confined.py:229-278; FS-009 confined.py:231-232; FS-010 confined.py:281-293; FS-011 confined.py:238-246.
"""confined / child_run invariants with fake process tables and bounded real helper processes.
Counterexample search only (NO_CEX_FOUND / COUNTEREXAMPLE)."""

from __future__ import annotations

import os
import signal
import subprocess
import sys

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import group_gone, reap_children, tmpdir  # noqa: F401

from cairnwork import child_run, confined, survivor_argv
from cairnwork.child_run import GAUGE_FAILED, run_child


def _cwd(root):
    """scope_roots must STRICTLY contain the run's cwd (proc_cwd.scope), so use a subdirectory."""
    cwd = root / "cwd"
    cwd.mkdir(exist_ok=True)
    return cwd


_SLEEP = [sys.executable, "-S", "-c", "import time;time.sleep(30)"]


@pytest.fixture
def popen_spy(monkeypatch):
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

    monkeypatch.setattr(subprocess, "Popen", spy)
    yield started
    for proc in started:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


@settings(max_examples=8)
@given(
    mode=st.sampled_from(
        ["raises_oserror", "raises_valueerror", "raises_timeout", "no_rows", "garbage"]
    )
)
def test_fs_005_memory_gauge_failure_fails_closed(monkeypatch, popen_spy, mode):
    """FS-005: a memory reading that cannot be taken while the group lives kills it and returns
    GAUGE_FAILED, never success; child_run.py:105-143. Real ps is replaced by a failing one."""
    real_run = subprocess.run

    def ps(argv, *a, **k):
        if argv and argv[0] == child_run._PS:
            if mode == "raises_oserror":
                raise OSError("no ps")
            if mode == "raises_valueerror":
                raise ValueError("bad")
            if mode == "raises_timeout":
                raise subprocess.TimeoutExpired(argv, 1)
            return subprocess.CompletedProcess(
                argv, 0, stdout="" if mode == "no_rows" else "x y z\nq\n"
            )
        return real_run(argv, *a, **k)

    monkeypatch.setattr(child_run.subprocess, "run", ps)
    out, timed_out, code = run_child(_SLEEP, b"", timeout=10, output_cap=100, memory_limit=10**12)
    assert (out, timed_out, code) == (b"", False, GAUGE_FAILED)
    assert group_gone(popen_spy[-1].pid, 3.0)


@settings(max_examples=9)
@given(kind=st.sampled_from(["file", "symlink", "fifo"]))
def test_fs_006_confined_log_creation_refuses_existing_paths(kind):
    """FS-006: log creation is O_EXCL|O_NOFOLLOW: an existing file, symlink or FIFO is refused and
    its target untouched; the child never starts. (The first draft passed a cwd outside the
    macOS scope roots: scope_roots is required.) confined.py:48."""
    with tmpdir() as root:
        target, log = root / "target", root / "log"
        if kind == "file":
            log.write_text("keep")
        elif kind == "symlink":
            target.write_text("keep")
            log.symlink_to(target)
        else:
            os.mkfifo(log)
        marker = root / "child-ran"
        with pytest.raises(FileExistsError):
            confined.execute(
                [sys.executable, "-S", "-c", f"open({str(marker)!r},'w')"],
                _cwd(root),
                {confined.RUN_TOKEN_VAR: "tok"},
                10,
                log,
                scope_roots=(str(root),),
            )
        assert not marker.exists()
        if kind in ("file", "symlink"):
            assert (log if kind == "file" else target).read_text() == "keep"


def test_fs_006b_confined_log_is_private_and_exclusive(popen_spy):
    """FS-006: a fresh log is created 0600 and the run is clean; confined.py:48."""
    with tmpdir() as root:
        log = root / "log"
        code, timed_out, survivors = confined.execute(
            [sys.executable, "-S", "-c", "print('hi')"],
            _cwd(root),
            {confined.RUN_TOKEN_VAR: "tok-6b"},
            10,
            log,
            scope_roots=(str(root),),
        )
        assert code == 0 and not timed_out and int(survivors) == 0
        assert log.read_bytes() == b"hi\n" and oct(os.stat(log).st_mode & 0o777) == "0o600"


@pytest.mark.parametrize("mode", ["interrupt", "timeout", "refused_kill"])
def test_fs_007_group_is_killed_on_every_way_out(popen_spy, mode):
    """FS-007: after confined.execute ends (interrupt, timeout) the group is dead; if the group
    kill is refused, survivors is non-zero; confined.py:75-86."""
    with pytest.MonkeyPatch.context() as mp, tmpdir() as root:
        env = {confined.RUN_TOKEN_VAR: f"tok-7-{mode}"}
        nap = (
            2 if mode == "refused_kill" else 60
        )  # a refused kill leaves them alive: keep that short
        argv = [
            sys.executable,
            "-S",
            "-c",
            f"import subprocess,sys,time;subprocess.Popen([sys.executable,'-S','-c','import time;time.sleep({nap})']);time.sleep({nap})",
        ]
        if mode == "interrupt":
            mp.setattr(
                confined,
                "_wait_unreaped",
                lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()),
            )
            with pytest.raises(KeyboardInterrupt):
                confined.execute(argv, _cwd(root), env, 5, root / "log", scope_roots=(str(root),))
        elif mode == "timeout":
            _code, timed_out, _surv = confined.execute(
                argv, _cwd(root), env, 0.4, root / "log", scope_roots=(str(root),)
            )
            assert timed_out
        else:
            mp.setattr(confined, "safe_killpg", lambda *a, **k: False)
            _code, _t, survivors = confined.execute(
                argv, _cwd(root), env, 0.3, root / "log", scope_roots=(str(root),)
            )
            assert int(survivors) >= 1
            try:  # the refusal was injected: clean up for real (the marker sweep may have done it already)
                os.killpg(popen_spy[-1].pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        assert group_gone(popen_spy[-1].pid, 3.0)


_ME = os.getpid()
_MINE = os.getuid()
_ROW = st.tuples(
    st.integers(2, 40).map(lambda n: _ME if n == 2 else n + 100000),  # pid (2 => the test process)
    st.integers(2, 6),  # pgid
    st.sampled_from([_MINE, _MINE + 1, 0]),  # uid
    st.sampled_from(["X=y", "Z=1", "X=yy", "A=b X=y"]),  # environment text
)


@settings(max_examples=40)
@given(
    rows=st.lists(_ROW, max_size=8, unique_by=lambda r: r[0]),
    skip=st.one_of(st.none(), st.integers(2, 6)),
)
def test_fs_008_sweep_kills_only_eligible_process_rows(monkeypatch, rows, skip):
    """FS-008: sweep_marked SIGKILLs exactly the rows that are the owner's uid, not this process,
    not in skip_group, and carry the marker; confined.py:229-278. The first draft stubbed
    _kill_marked with a wrong return shape (TypeError in src); this one drives the real code."""
    killed = []
    monkeypatch.setattr(confined, "_processes_with_environment", lambda: list(rows))
    monkeypatch.setattr(confined.os, "kill", lambda pid, sig: killed.append((pid, sig)))
    monkeypatch.setattr(survivor_argv, "note", lambda *a, **k: None)
    confined.sweep_marked("X", "y", skip_group=skip)
    want = sorted(
        pid
        for pid, pgid, uid, env in rows
        if uid == _MINE and pid != _ME and pgid != skip and "X=y" in env
    )
    assert sorted(p for p, _ in killed) == want
    assert all(sig == signal.SIGKILL for _, sig in killed)


@settings(max_examples=6)
@given(why=st.sampled_from(["table", "account"]))
def test_fs_009_unreadable_process_table_is_not_clean(monkeypatch, why):
    """FS-009: an unreadable process table or an unknown worker account is UNLISTED, never gone; confined.py:231-232."""
    monkeypatch.setattr(
        confined, "_processes_with_environment", lambda: None if why == "table" else []
    )
    monkeypatch.setattr(confined, "_account_uid", lambda _name: None)
    result = confined.sweep_marked("X", "y", account=None if why == "table" else "nobody-such-user")
    assert not result.listed and not result.gone


_LOOK = st.sampled_from(["clean", "dirty", "unlisted", "vanished"])


def _sweep(kind):
    return confined.Sweep(
        listed=kind != "unlisted", killed=int(kind == "dirty"), vanished=int(kind == "vanished")
    )


@settings(max_examples=60)
@given(flags=st.lists(_LOOK, min_size=1, max_size=14))
def test_fs_010_confirmation_requires_two_clean_looks_in_a_row(monkeypatch, flags):
    """FS-010: confirm_gone says gone only after two consecutive clean looks, never when the table
    is unreadable and never when tries run out. The first draft padded the look stream with a
    clean sweep (making a single clean look 'confirm'); here missing looks are dirty;
    confined.py:281-293."""
    monkeypatch.setattr(confined.time, "sleep", lambda s: None)
    looks = iter(flags)
    calls = []

    def again():
        calls.append(1)
        return _sweep(next(looks, "dirty"))

    first = _sweep(next(looks))
    result = confined.confirm_gone(first, again)
    # oracle: replay the same stream
    seq = (flags + ["dirty"] * 20)[: 1 + confined.CONFIRM_TRIES]
    clean, expect_gone, i = int(seq[0] == "clean"), None, 0
    last = seq[0]
    while True:
        if clean >= 2 or last == "unlisted" or i >= confined.CONFIRM_TRIES:
            break
        i += 1
        last = seq[i]
        clean = clean + 1 if last == "clean" else 0
    expect_gone = clean >= 2
    assert result.gone == expect_gone
    assert len(calls) <= confined.CONFIRM_TRIES


@settings(max_examples=40)
@given(reused=st.booleans(), hidden_marked=st.booleans(), pid=st.integers(10, 5000))
def test_fs_011_pid_reuse_never_kills_an_unmarked_process(monkeypatch, reused, hidden_marked, pid):
    """FS-011: a listed marked pid is killed before hidden rows are re-read; if that pid is then
    reused by an unrelated process (re-read row without the marker) it is not killed again, and a
    hidden row only dies when its re-read environment holds the marker; confined.py:238-246."""
    events = []
    listed = (pid, 7, _MINE, "X=y")
    hidden = (pid + 1, 7, _MINE, None)
    monkeypatch.setattr(confined, "_processes_with_environment", lambda: [listed, hidden])
    monkeypatch.setattr(survivor_argv, "note", lambda *a, **k: None)
    monkeypatch.setattr(confined.os, "kill", lambda p, s: events.append(("kill", p)))

    def resolve(rows, mine):
        events.append(("resolve", None))
        if reused:  # the listed pid now belongs to an unrelated process; the hidden one resolves
            return [
                (pid, 7, _MINE, "UNRELATED=1"),
                (pid + 1, 7, _MINE, "X=y" if hidden_marked else "Q=1"),
            ]
        return [(pid + 1, 7, _MINE, "X=y" if hidden_marked else "Q=1")]

    monkeypatch.setattr(confined, "_resolve_hidden", resolve)
    confined.sweep_marked("X", "y")
    kills = [p for kind, p in events if kind == "kill"]
    assert events[0] == ("kill", pid), "listed marked row must be killed before the hidden re-read"
    assert kills.count(pid) == 1, "reused pid killed a second time"
    assert (pid + 1 in kills) == hidden_marked

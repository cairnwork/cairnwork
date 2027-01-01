"""darwin_ps: the survivor sweep's macOS process table, read from the kernel as ps reads it."""

from __future__ import annotations

import ctypes
import errno
import os
import signal
import struct
import subprocess
import sys
import time

import pytest

from cairnwork import confined, darwin_ps

ME = os.getuid()
DARWIN = pytest.mark.skipif(sys.platform != "darwin", reason="the macOS kernel process table")


def _record(pid: int, pgid: int, uid: int, stat: int = 2) -> bytes:
    raw = bytearray(darwin_ps._KINFO_SIZE)
    raw[darwin_ps._P_STAT] = stat
    struct.pack_into("=i", raw, darwin_ps._P_PID, pid)
    struct.pack_into("=I", raw, darwin_ps._CR_UID, uid)
    struct.pack_into("=i", raw, darwin_ps._E_PGID, pgid)
    return bytes(raw)


def _args(argc: int, *strings: bytes, path: bytes = b"/bin/x", pad: int = 3) -> bytes:
    return (
        argc.to_bytes(4, sys.byteorder) + path + b"\0" * pad + b"".join(s + b"\0" for s in strings)
    )


def test_rows_carry_pid_pgid_uid_by_ascending_pid_and_leave_zombies_out(monkeypatch):
    words = {10: {"CAIRNWORK_ATTEMPT=a1"}, 11: None, 13: {"/sbin/launchd"}}
    monkeypatch.setattr(darwin_ps, "_words", lambda pid: words[pid])
    raw = _record(11, 7, ME) + _record(12, 12, ME, darwin_ps._SZOMB) + _record(10, 10, ME)
    monkeypatch.setattr(darwin_ps, "_kinfo", lambda names: _record(13, 1, 0, 1) + raw)
    assert darwin_ps.table() == [
        (10, 10, ME, {"CAIRNWORK_ATTEMPT=a1"}),
        (11, 7, ME, None),
        (13, 1, 0, {"/sbin/launchd"}),
    ]


@pytest.mark.parametrize("raw", [None, b""])
def test_a_table_that_cannot_be_read_is_unknown(monkeypatch, raw):
    monkeypatch.setattr(darwin_ps, "_kinfo", lambda names: raw)
    assert darwin_ps.table() is None


def test_re_reading_drops_the_gone_and_an_error_is_unknown(monkeypatch):
    answers: dict[int, bytes | None] = {
        11: _record(11, 11, ME),
        12: b"",
        13: _record(13, 13, ME, darwin_ps._SZOMB),
    }
    monkeypatch.setattr(darwin_ps, "_words", lambda pid: {"/bin/sh", "CAIRNWORK_ATTEMPT=a1"})
    monkeypatch.setattr(darwin_ps, "_kinfo", lambda names: answers[names[-1]])
    assert darwin_ps.reread({11, 12, 13}) == {11: {"/bin/sh", "CAIRNWORK_ATTEMPT=a1"}}
    answers[12] = None
    assert darwin_ps.reread({11, 12}) is None  # an error is not "gone"


class _Sysctl:
    """A stand-in for libSystem's sysctl: sizes, then answers, each a (return, errno, length)."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), 0

    def sysctl(self, mib, n, buf, size, new, newlen):
        rc, err, length = self.answers[min(self.calls, len(self.answers) - 1)]
        self.calls += 1
        size._obj.value = length
        if buf is not None and rc == 0:
            ctypes.memmove(buf, _record(5, 5, ME) * (length // darwin_ps._KINFO_SIZE), length)
        ctypes.set_errno(err)
        return rc


def _with(monkeypatch, lib):
    monkeypatch.setattr(darwin_ps, "_lib", lambda: lib)
    return darwin_ps._kinfo((1, 14, 0))


def test_the_buffer_grows_when_processes_started_meanwhile(monkeypatch):
    size = darwin_ps._KINFO_SIZE
    lib = _Sysctl((0, 0, size), (-1, errno.ENOMEM, 0), (0, 0, 2 * size), (0, 0, 2 * size))
    assert _with(monkeypatch, lib) == _record(5, 5, ME) * 2
    assert lib.calls == 4


@pytest.mark.parametrize(
    "answers",
    [
        [(-1, errno.EPERM, 0)],  # sizing refused
        [(0, 0, 648), (-1, errno.EINVAL, 0)],  # filling refused
        [(0, 0, 648), (-1, errno.ENOMEM, 0)],  # still too small after every resize
        [(0, 0, 100), (0, 0, 100)],  # not whole records
    ],
)
def test_a_refused_or_malformed_read_is_none(monkeypatch, answers):
    assert _with(monkeypatch, _Sysctl(*answers)) is None


@pytest.mark.parametrize(
    ("raw", "words"),
    [
        (_args(2, b"/bin/sleep", b"9", b"A=1", b"CAIRNWORK_ATTEMPT=a1"),
         {"/bin/sleep", "9", "A=1", "CAIRNWORK_ATTEMPT=a1"}),
        (_args(1, b"sh -c x", b"A=1"), {"sh", "-c", "x", "A=1"}),  # split at spaces, like ps
        (_args(1, b"sh", b"A=1", b"", b"B=2"), {"sh", "A=1"}),  # the environment ends at ""
        (_args(1, b"sh", pad=1), {"sh"}),  # an environment withheld: arguments only
        (_args(1, b"a\tCAIRNWORK_ATTEMPT=a1"), {"a\\011CAIRNWORK_ATTEMPT=a1"}),  # no hidden word
        (_args(1, b"caf\xc3\xa9"), {"caf\\303\\251"}),
        (_args(0, b"x"), None),
        (_args(1, b"", b""), None),  # no word
        (b"\x01\0\0\0/bin/x", None),  # no terminated string
        (b"\x01\0", None),
    ],
)  # fmt: skip
def test_the_words_are_those_ps_prints(raw, words):
    assert darwin_ps._parse(raw) == words


def _child(**extra: str) -> subprocess.Popen:
    env = {"PATH": "/usr/bin:/bin", **extra}
    # A framework-Python venv stub execs Python.app first: the pre-exec image already shows the
    # marker, and the table and ps agree on it. The child says "up" only once Python code runs,
    # that is, once the final image is in place.
    code = "import sys, time; print('up', flush=True); sys.stdout.close(); time.sleep(60)"
    child = subprocess.Popen(  # noqa: S603
        [sys.executable, "-c", code], env=env, start_new_session=True, stdout=subprocess.PIPE
    )
    assert child.stdout is not None
    assert child.stdout.readline() == b"up\n"
    child.stdout.close()
    return child


def _ps_words(pid: int) -> set[str]:
    done = subprocess.run(  # noqa: S603 - fixed argv, an integer pid
        ["/bin/ps", "-wwE", "-o", "command=", "-p", str(pid)],
        capture_output=True,
        text=True,
        check=True,
    )
    return set(done.stdout.split())


def _until(predicate, limit: float = 10.0) -> bool:
    end = time.monotonic() + limit
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.02)
    return False


@DARWIN
def test_a_live_child_reads_as_ps_shows_it():
    child = _child(CAIRNWORK_ATTEMPT="a1-darwin-ps", PLAIN="x y")
    try:
        marker = "CAIRNWORK_ATTEMPT=a1-darwin-ps"

        def settled() -> bool:
            # _child returned after the final image is in place; wait for the table to show it.
            words = (darwin_ps.reread({child.pid}) or {}).get(child.pid) or ()
            return marker in words and set(words) == _ps_words(child.pid)

        _until(settled)  # on timeout the asserts below fail with the real diff
        (row,) = [r for r in darwin_ps.table() or [] if r[0] == child.pid]
        assert row[:3] == (child.pid, child.pid, ME)
        assert row[3] == _ps_words(child.pid)
        assert darwin_ps.reread({child.pid}) == {child.pid: row[3]}
        assert confined._processes_with_environment() is not None
    finally:
        child.kill()
        child.wait()
    assert darwin_ps.reread({child.pid}) == {}


@DARWIN
def test_a_zombie_is_gone_from_both_reads():
    child = _child(CAIRNWORK_ATTEMPT="a1-zombie")
    try:
        os.kill(child.pid, signal.SIGKILL)  # not reaped: a zombie until wait()

        def listed() -> bool:
            return any(r[0] == child.pid for r in darwin_ps.table() or [])

        assert _until(lambda: not listed())
        assert darwin_ps.reread({child.pid}) == {}
    finally:
        child.wait()


@DARWIN
def test_another_users_process_is_listed_with_its_uid_and_hidden_words():
    rows = darwin_ps.table()
    assert rows is not None
    (launchd,) = [r for r in rows if r[0] == 1]
    assert launchd[1:3] == (1, 0)
    if ME != 0:
        assert launchd[3] is None  # KERN_PROCARGS2 refuses another user's process

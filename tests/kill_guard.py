"""Test-run guard for os.kill / os.killpg (#1849): a test may signal only its own descendants.

A scan once SIGKILLed a whole desktop. Under test, a non-zero signal reaches only the test
process itself or a process it started: a recorded Popen child, anything below the test
process in the process table, or a group or session a recorded child leads. A recorded child
counts only while it is unreaped (its number may be reused afterwards). Signal 0 only asks
whether a pid exists and always passes. A target that is already gone passes through, so the
real call raises the ProcessLookupError the code under test expects. The guard fails closed:
a process table that cannot be read (or lacks this process) refuses every non-zero signal.
An orphan stays ours only while its start time (ps lstart) is the one first seen; adopt() takes
only a process that started after the test began, so a reused pid or group number is a stranger.
Scope: only os.kill / os.killpg called inside the test process; sudo, /bin/kill and signals
sent by child processes are not covered.
"""

from __future__ import annotations

import calendar
import os
import signal
import subprocess
import time
from contextlib import suppress

_PS = "/bin/ps"
MAX_FREEZE_PASSES = 64  # looks taken at most while freezing a family about to be SIGKILLed


class KillGuardError(BaseException):  # noqa: N818 - BaseException: `except Exception` must not eat it
    """A test tried to signal a process that is not its own (or the table was unreadable)."""


REAL_KILL = os.kill  # for a test's own detached orphan, whose pid it read from its own file
_REAL_POPEN = subprocess.Popen  # a test may patch subprocess.Popen: the guard's ps must not


def _ps() -> tuple[int, str]:
    try:
        with _REAL_POPEN(  # noqa: S603 - fixed argv
            [_PS, "-axo", "pid=,ppid=,pgid="],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as proc:
            try:
                out, _ = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            return proc.returncode, out
    except (OSError, subprocess.SubprocessError) as exc:
        raise KillGuardError(f"process table unreadable ({exc!r}): refusing to signal") from exc


def _table() -> dict[int, tuple[int, int]]:
    code, text = _ps()
    out = text if code == 0 else ""
    rows: dict[int, tuple[int, int]] = {}
    for line in out.splitlines():
        fields = line.split()
        if len(fields) == 3 and all(f.isdigit() for f in fields):
            rows[int(fields[0])] = (int(fields[1]), int(fields[2]))
    if os.getpid() not in rows:  # a readable table always lists this very process
        raise KillGuardError("process table unreadable or incomplete: refusing to signal")
    return rows


def _starts() -> dict[int, int]:
    """Start time (epoch seconds) of every process, from ``ps -o lstart=``. Empty when it cannot
    be read: then nothing is recognised as ours by lineage or adopt (fails closed)."""
    try:
        with _REAL_POPEN(  # noqa: S603 - fixed argv
            [_PS, "-axo", "pid=,lstart="],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={"LC_ALL": "C", "PATH": "/usr/bin:/bin", "TZ": "UTC0"},  # lstart in UTC: see timegm
        ) as proc:
            try:
                out, _ = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return {}
            if proc.returncode != 0:
                return {}
    except (OSError, subprocess.SubprocessError):
        return {}
    found: dict[int, int] = {}
    for line in out.splitlines():
        pid, _, when = line.strip().partition(" ")
        try:
            found[int(pid)] = calendar.timegm(time.strptime(when.strip(), "%a %b %d %H:%M:%S %Y"))
        except ValueError:
            continue
    return found


def _argv(pid: int) -> str:
    """The command line of ``pid`` (``ps -o command=``); empty when it cannot be read."""
    try:
        with _REAL_POPEN(  # noqa: S603 - fixed argv
            [_PS, "-o", "command=", "-p", str(int(pid))],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        ) as proc:
            try:
                out, _ = proc.communicate(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                return ""
            return out if proc.returncode == 0 else ""
    except (OSError, subprocess.SubprocessError):
        return ""


def _descendants(table: dict[int, tuple[int, int]]) -> set[int]:
    found = {os.getpid()}
    grew = True
    while grew:
        grew = False
        for pid, (ppid, _pgid) in table.items():
            if ppid in found and pid not in found:
                found.add(pid)
                grew = True
    return found


def _below(table: dict[int, tuple[int, int]], root: int) -> set[int]:
    """``root`` and everything under it in ``table``."""
    found = {root}
    grew = True
    while grew:
        grew = False
        for pid, (ppid, _pgid) in table.items():
            if ppid in found and pid not in found:
                found.add(pid)
                grew = True
    return found


ACTIVE: list = []  # the guard installed for the running test (conftest)


def adopt(pid: int) -> int:
    """A test names a detached process of its own (a daemon its subprocess started, whose pid it
    read from its own state or pid file) so it may be signalled; returns the pid."""
    if ACTIVE:
        ACTIVE[-1].adopt(pid)
    return pid


class Guard:
    def __init__(self, real_kill, real_killpg) -> None:
        self.real_kill, self.real_killpg = real_kill, real_killpg
        self.started: list[subprocess.Popen] = []  # Popen children this process started
        self.t0 = int(time.time())  # a process must have started at or after this to be adopted
        # pid -> start time of every process seen below this process (an orphan stays ours, a
        # pid reused by a stranger has another start time and no longer matches)
        self.lineage: dict[int, int] = {}
        self._now: dict[int, int] = {}  # start times as of the last look
        # what the last freeze could not guarantee: ("passes", n) when the family was still
        # growing after n looks, ("sigstop", pid, errno) for a member that could not be stopped
        self.freeze_gaps: list[tuple] = []
        self.blind_looks = 0  # looks that could not read the table or the start times: nobody
        # was remembered

    def adopt(self, pid: int) -> None:
        """Remember a detached process of this test; only one that started after the test began
        (and whose start time is known) is accepted."""
        start = _starts().get(pid)
        if start is not None and start >= self.t0:
            self.lineage[pid] = start

    def _look(self) -> dict[int, tuple[int, int]]:
        """Read the table and remember who is below this process right now: a descendant whose
        parent is later killed is reparented to launchd and no longer shows as one."""
        self.blind_looks += 1  # until both are read
        table = _table()
        self._now = _starts()
        self.blind_looks -= bool(self._now)
        for pid in _descendants(table):
            if pid in self._now:
                self.lineage[pid] = self._now[pid]
        return table

    def _own(self, table: dict[int, tuple[int, int]]) -> set[int]:
        reaped = {p.pid for p in self.started if p.pid in table and p.poll() is not None}
        same = {p for p, start in self.lineage.items() if self._now.get(p) == start}
        return (_descendants(table) | same) - reaped

    def _known(self, pid) -> str:
        """What a refusal rests on, for the message only (#1939)."""
        if not isinstance(pid, int):
            return ""
        return (
            f" [seen below this test with start {self.lineage.get(pid)}, start now"
            f" {self._now.get(pid)}; looks that read nothing: {self.blind_looks};"
            f" last freeze: {self.freeze_gaps or 'complete or none'}]"
        )

    def _live_started(self) -> set[int]:
        """Pids of recorded children that are still unreaped (their number is still theirs)."""
        return {p.pid for p in self.started if p.poll() is None}

    def _led_numbers(self, table: dict[int, tuple[int, int]]) -> set[int]:
        """Group numbers a recorded child leads: unreaped children, and reaped children whose
        number is still free in the table (a group outlives its leader, and the kernel does not
        reuse a number while a group has that id; a number the table lists as a process again is
        a stranger that reused it)."""
        return self._live_started() | {p.pid for p in self.started if p.pid not in table}

    def _mine(self, pid: int) -> bool:
        live = self._live_started()
        if pid == os.getpid() or pid in live:
            with suppress(KillGuardError):
                self._look()  # note the family before this signal may orphan part of it
            return True
        table = self._look()
        if pid not in table:
            return True  # gone: the real call raises ProcessLookupError
        own = self._own(table)
        led = {table[p][1] for p in own if p in table} | self._led_numbers(table)
        return pid in own or table[pid][1] in led - {os.getpgrp()}  # never our own group

    def _freeze(self, pid: int, stopped: set[int]) -> None:
        """Stop ``pid`` and what runs below it, so nothing forks between the look at the family
        and the kill: a child started in that gap is orphaned unseen and then refused as a
        stranger (a SIGKILLed test driver, its sweep). A stopped process still takes SIGKILL.
        ``stopped`` is the caller's: it names everything stopped even if this is interrupted."""
        self.freeze_gaps = []
        for _ in range(MAX_FREEZE_PASSES):
            try:
                table = self._look()
            except KillGuardError:
                return
            fresh = _below(table, pid) - stopped - {os.getpid()}
            if not fresh:
                return  # a whole look found nobody new: the family is stopped
            for member in fresh:
                stopped.add(member)  # before the signal: an interrupt in between still resumes it
                try:
                    self.real_kill(member, signal.SIGSTOP)
                except OSError as exc:  # gone (ESRCH) or not ours to stop (EPERM): say so
                    self.freeze_gaps.append(("sigstop", member, exc.errno))
        self.freeze_gaps.append(("passes", MAX_FREEZE_PASSES))  # still growing: not frozen

    def kill(self, pid, sig):
        stopped: set[int] = set()
        sent = False
        try:
            if sig == signal.SIGKILL and isinstance(pid, int) and pid in self._live_started():
                self._freeze(pid, stopped)
            if sig != 0 and (not isinstance(pid, int) or pid <= 1 or not self._mine(pid)):
                why = self._known(pid)
                raise KillGuardError(f"test signalled pid {pid!r} (signal {sig}): not its own{why}")
            sent = True  # from here the signal is delivered (or raises): pid is not resumed
            return self.real_kill(pid, sig)
        finally:
            for member in stopped if not sent else stopped - {pid}:
                with suppress(OSError):
                    self.real_kill(member, signal.SIGCONT)

    def killpg(self, group, sig):
        if sig != 0:
            ok = isinstance(group, int) and group > 1 and group != os.getpgrp()
            if ok and group in self._live_started():
                with suppress(KillGuardError):
                    self._look()
            elif ok:
                table = self._look()
                ok = (
                    not any(g == group for _p, g in table.values())
                    or group in self._led_numbers(table)
                    or any(table[p][1] == group for p in self._own(table) if p in table)
                )  # an empty group passes: the real call raises ProcessLookupError
            if not ok:
                raise KillGuardError(f"test signalled group {group!r} (signal {sig}): not its own")
        return self.real_killpg(group, sig)

    def record(self, init):
        def wrapped(popen, *args, **kwargs):
            init(popen, *args, **kwargs)
            self.started.append(popen)

        return wrapped

"""#2228 as a property: a takeover releases the card only when no owner process that began after
the attempt was dispatched and works inside the attempt's clone is left. Each such process is
killed, and one that refuses the kill keeps the fence; a process elsewhere, one older than the
dispatch, and any process of an attempt with no DISPATCHED entry is never signalled. Driven
through ``Intake.supersede`` over a fake process table: no real process is read or signalled."""

from __future__ import annotations

import os
import struct
import sys
import tempfile
import time
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import confined, proc_cwd, survivor_argv
from cairnwork.intake import OWNER, Intake
from cairnwork.ownership import TakeoverRefused

ATTEMPT = "a0123456789abcdef"
FAKE = 5_000_001  # above any real pid
INSIDE = (ATTEMPT, f"{ATTEMPT}/src/deep")  # the clone and below, relative to the run root
OUTSIDE = ("", f"{ATTEMPT}0", "a1111111111111111", f"a1111111111111111/{ATTEMPT}")

# one process each: (working directory, began after the dispatch, refuses the kill)
PROCESS = st.tuples(st.sampled_from(INSIDE + OUTSIDE), st.booleans(), st.booleans())


def _fake_processes(patch, procs, runs):
    """Fake process table, readers and kill; returns (pids alive, pids signalled)."""
    # no verifier account, whatever the host has: its Linux run root (/var/lib/cairnwork/runs) is
    # not a sweep root of the macOS reader faked below, so it would skip every directory
    patch.setattr(Intake, "verifier_account", lambda self: None)
    table = {FAKE + i: proc for i, proc in enumerate(procs)}
    alive, signalled = set(table), set()
    now = time.time()

    def rows():
        return [(pid, pid, os.getuid(), ["/bin/sleep", "60"]) for pid in sorted(alive)]

    def kill(pid, sig):
        if pid not in table:
            raise AssertionError(f"a real pid reached os.kill: {pid}")
        signalled.add(pid)
        if table[pid][2]:
            raise PermissionError(1, "Operation not permitted")
        alive.discard(pid)

    def started(pid):
        return struct.pack("<QQ", int(now + 60 if table[pid][1] else now - 3600), 0)

    def no_system():
        raise AssertionError("a real process reader was called")

    patch.setattr(os, "kill", kill)  # first: before any reader is faked
    patch.setattr(proc_cwd, "_system", no_system)
    patch.setattr(proc_cwd, "_MACOS", True)
    patch.setattr(proc_cwd, "_argmax", lambda: 4096)
    # KERN_PROCARGS2 with one argument and no environment entry: the environment is withheld
    buffer = (1).to_bytes(4, sys.byteorder) + b"/bin/x\0\0x\0\0"
    patch.setattr(proc_cwd, "_sysctl", lambda names, size: buffer)
    patch.setattr(proc_cwd, "_started", started)
    patch.setattr(proc_cwd, "cwd_of", lambda pid: os.path.join(runs, table[pid][0]).rstrip("/"))
    patch.setattr(survivor_argv, "note", lambda seen, pid: None)
    patch.setattr(confined, "_processes_with_environment", rows)
    patch.setattr(confined, "_restricted", lambda: "")
    patch.setattr(confined, "CONFIRM_WAIT", 0)
    return alive, signalled


def _fenced_task(intake, journaled):
    """A FAILED task whose attempt's processes are not yet shown gone; its clone is removed."""
    ledger = intake.ledger
    task_id = ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
    ledger.set_status(task_id, "DISPATCHED")
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    if journaled:
        intake.journal.record(task_id, ATTEMPT, "DISPATCHED")
    return task_id


@given(st.lists(PROCESS, min_size=1, max_size=4), st.booleans())
@example([(ATTEMPT, True, False)], True)  # left in the clone: killed, then released
@example([(f"{ATTEMPT}/src/deep", True, True)], True)  # refuses the kill: the fence stays
@example([(f"{ATTEMPT}0", True, True), (ATTEMPT, False, True)], True)  # neither is the attempt's
@example([(ATTEMPT, True, True)], False)  # no dispatch time: nothing is tied by its directory
def test_takeover_releases_only_after_the_clone_is_swept(procs, journaled):
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        intake = Intake(Path(tmp).resolve() / "state")
        intake.run_root.mkdir(parents=True)
        task_id = _fenced_task(intake, journaled)
        alive, signalled = _fake_processes(patch, procs, str(intake.run_root))
        tied = {
            FAKE + i: refuses
            for i, (where, after, refuses) in enumerate(procs)
            if journaled and after and where in INSIDE
        }
        stubborn = {pid for pid, refuses in tied.items() if refuses}

        try:
            intake.supersede(task_id)
            refused = ""
        except TakeoverRefused as exc:
            refused = str(exc)

        left = alive & set(tied)
        assert refused or not left, f"released with the attempt's processes {left} still running"
        assert signalled == set(tied), f"signalled {signalled}, the attempt's are {set(tied)}"
        assert left == stubborn
        assert bool(refused) == bool(stubborn), refused
        assert intake.ledger.get(task_id=task_id).status == ("FAILED" if refused else "SUPERSEDED")
        assert bool(intake.ledger.unswept_attempt(task_id)) == bool(refused)

"""#2246 as a property: while a FAILED attempt's processes are not shown gone, its run
directories stay, emptied of files, so a later sweep can still tie a process to the attempt by
its working directory. Over generated trees in every run directory, the process alive or not
with its cwd at any directory of any of them, and a recovery that cannot read the process table
or cannot kill: no file or link is left, the takeover refuses while the process lives, and once
it can be killed the task is released, no process is left and the directories are gone. Fake
process table, readers and kill (test_takeover_cwd.World): no real process is read or
signalled."""

from __future__ import annotations

import struct
import tempfile
from pathlib import Path
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st
from test_proc_cwd import _procargs
from test_takeover_cwd import ATTEMPT, World

import cairnwork.confined as confined
from cairnwork import cleanup_sweep, proc_cwd, recovery, survivor_argv, takeover
from cairnwork.journal import Journal
from cairnwork.ownership import OWNER, OwnershipLedger, TakeoverRefused

NAME = f"{ATTEMPT}-x-v0000000000000001"
PLACES = [ATTEMPT, f"{NAME}.work/{NAME}", f"{NAME}.abc123/run/tmp"]
SUBDIRS = st.lists(st.sampled_from(["d1", "d2", "d3"]), min_size=1, max_size=3).map("/".join)
# (run directory, directory inside it, what is put there); "git" is a .git directory
ENTRIES = st.lists(
    st.tuples(st.sampled_from(PLACES), SUBDIRS, st.sampled_from(["dir", "file", "link", "git"])),
    min_size=1,
    max_size=6,
)
NO_NOTARY: Any = None  # no candidate was journaled, so no verdict is asked for


def _fake(patch: pytest.MonkeyPatch, world: World) -> None:
    def no_system() -> None:
        raise AssertionError("a real process reader was called")

    patch.setattr(proc_cwd.os, "kill", world.kill)  # first: before any reader is faked
    patch.setattr(proc_cwd, "_system", no_system)
    patch.setattr(proc_cwd, "_MACOS", True)
    patch.setattr(proc_cwd, "_argmax", lambda: 4096)
    patch.setattr(proc_cwd, "_sysctl", lambda names, size: _procargs([b"x"], []))
    patch.setattr(proc_cwd, "_platform_binary", lambda pid: True)
    patch.setattr(proc_cwd, "_started", lambda pid: struct.pack("<QQ", int(world.began), 0))
    patch.setattr(proc_cwd, "cwd_of", lambda pid: world.cwd)
    patch.setattr(confined, "_restricted", lambda: "")
    patch.setattr(confined, "CONFIRM_WAIT", 0)
    patch.setattr(survivor_argv, "note", lambda seen, pid: None)
    # st_birthtime is not on every platform; no directory still means no sweep by directory
    for module in (cleanup_sweep, recovery):
        patch.setattr(module, "dirs_since", lambda dirs: 0.0 if dirs else None)


@given(ENTRIES, st.data(), st.booleans(), st.booleans())
def test_run_directories_stay_until_the_processes_are_shown_gone(entries, data, unread, alive):
    with tempfile.TemporaryDirectory() as made, pytest.MonkeyPatch.context() as patch:
        top = Path(made).resolve()
        runs, outside = top / "runs", top / "outside"
        outside.mkdir()
        (outside / "keep").write_text("not the attempt's")
        dirs = [runs / place for place in PLACES]
        for each in dirs:
            each.mkdir(parents=True)
        for number, (place, sub, kind) in enumerate(entries):
            here = runs / place / sub
            here.mkdir(parents=True, exist_ok=True)
            dirs += [here, *[p for p in here.parents if runs / place in p.parents]]
            if kind == "file":
                (here / f"f{number}").write_text("hidden test")
            elif kind == "link":
                (here / f"l{number}").symlink_to(outside)
            elif kind == "git":
                (here / ".git").mkdir(exist_ok=True)
                (here / ".git" / f"f{number}").write_text("hidden test")
        cwd = data.draw(st.sampled_from(sorted(set(dirs))), label="cwd")

        world = World()
        world.alive, world.cwd = alive, str(cwd)
        # the first look fails: the process table cannot be read, or the kill is refused
        world.refuses = not unread
        _fake(patch, world)
        patch.setattr(
            confined, "_processes_with_environment", (lambda: None) if unread else world.rows
        )
        ledger = OwnershipLedger(top / "own.sqlite")
        task_id = ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
        journal = Journal(top / "journal.sqlite")
        journal.record(task_id, ATTEMPT, "DISPATCHED", str(runs))
        ledger.set_status(task_id, "DISPATCHED")
        drawn = f"alive={alive} unread={unread} cwd={cwd.relative_to(runs)}"

        [done] = recovery.recover(
            ledger=ledger,
            notary=NO_NOTARY,
            journal=journal,
            run_root=runs,
            verifier_account=None,
        )
        assert done.new_status == "FAILED"

        # the table can be read now, but the process cannot be killed
        patch.setattr(confined, "_processes_with_environment", world.rows)
        world.refuses = True
        unswept = ledger.unswept_attempt(task_id) is not None
        assert unswept or not (alive and world.alive), f"{drawn}: no mark, process running"
        if unswept:
            assert not [p for p in runs.rglob("*") if p.is_symlink() or not p.is_dir()], drawn
            try:
                takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
            except TakeoverRefused:
                assert alive, f"{drawn}: refused with no process"
            else:
                assert not alive, f"{drawn}: released with the process running"
            if alive:
                assert cwd.is_dir(), f"{drawn}: the process's directory is gone"
                world.refuses = False
                takeover.supersede(ledger, task_id, run_root=runs, journal=journal)

        assert ledger.get(task_id=task_id).status == ("SUPERSEDED" if unswept else "FAILED")
        assert not (alive and world.alive), f"{drawn}: released with the process running"
        if unswept:
            assert not [p for p in dirs if p.exists()], f"{drawn}: directories left behind"
        assert (outside / "keep").read_text() == "not the attempt's"

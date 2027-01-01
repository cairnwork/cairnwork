"""#2248 as a property: a look that could not list the state's run root never counts the
attempt's processes as gone. Over every owner mode of that root, closed before recovery or only
before the takeover, with the process alive or not and its cwd in any of the run directories:
while the root cannot be listed and searched, recovery leaves the FAILED task marked and the
takeover refuses; once it can, the takeover releases the task and no process is left. Fake
process table, readers and kill (test_takeover_cwd.World): no real process is read or
signalled."""

from __future__ import annotations

import os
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

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root lists a closed directory")

NAME = f"{ATTEMPT}-x-v0000000000000001"
PLACES = [ATTEMPT, f"{NAME}.work/{NAME}", f"{NAME}.abc123/run/tmp"]
MODES = st.integers(0, 7).map(lambda bits: bits << 6)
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


@given(MODES, st.booleans(), st.booleans(), st.sampled_from(PLACES))
def test_an_unlisted_run_root_is_never_a_clean_sweep(mode, late, alive, place):
    unseen = mode & 0o500 != 0o500  # listing needs read, looking inside needs search
    with tempfile.TemporaryDirectory() as made, pytest.MonkeyPatch.context() as patch:
        top = Path(made).resolve()
        runs = top / "runs"
        for each in PLACES:
            (runs / each).mkdir(parents=True)
        world = World()
        world.alive, world.cwd = alive, str(runs / place)
        _fake(patch, world)
        ledger = OwnershipLedger(top / "own.sqlite")
        task_id = ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
        journal = Journal(top / "journal.sqlite")
        journal.record(task_id, ATTEMPT, "DISPATCHED", str(runs))
        ledger.set_status(task_id, "DISPATCHED")
        drawn = f"mode={mode:o} late={late} alive={alive} cwd={place}"
        try:
            # late: recovery could not read the process table, so it marked the task and kept
            # the directories; the root closes only after that
            rows = (lambda: None) if late else world.rows
            patch.setattr(confined, "_processes_with_environment", rows)
            if not late:
                runs.chmod(mode)
            [done] = recovery.recover(
                ledger=ledger,
                notary=NO_NOTARY,
                journal=journal,
                run_root=runs,
                verifier_account=None,
            )
            assert done.new_status == "FAILED"
            if not late:
                assert done.sweep_unavailable == unseen, f"{drawn}: {done.detail!r}"
            if late:
                patch.setattr(confined, "_processes_with_environment", world.rows)
                runs.chmod(mode)

            if unseen:
                assert ledger.unswept_attempt(task_id) is not None, f"{drawn}: no mark"
                with pytest.raises(TakeoverRefused):
                    takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
                assert ledger.get(task_id=task_id).status == "FAILED"
                runs.chmod(0o700)

            got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
            assert got.status == "SUPERSEDED"
            assert not (alive and world.alive), f"{drawn}: released with the process running"
        finally:
            runs.chmod(0o700)

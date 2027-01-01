"""#1832 (#1827) as a property: a dead run is called clean only when no process of any account it
ran under is left. The verifier account (and, for recovery, the journaled worker account) is named
to the sweep, so one of its processes keeps the attempt, its environment hidden or cleared; a third
user's process never does. Fake process table and account uids: no real process is read or
signalled."""

from __future__ import annotations

import contextlib
import tempfile
from pathlib import Path
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import confined, proc_start, recovery, survivor_argv, unswept, verify_candidate
from cairnwork.intake import Intake
from cairnwork.journal import Journal
from cairnwork.ownership import OWNER, OwnershipLedger

ATTEMPT = "a0123456789abcdef"
# none is root's uid or a developer's, so none is ever "the owner"
UIDS = {"cw-verifier": 4242, "cw-worker": 4141, "cw-bystander": 4343}
NO_NOTARY: Any = None  # no candidate was journaled, so no verdict is asked for
# (whose process, its environment): None is hidden, an empty set is cleared
PROCESS = st.tuples(st.sampled_from(sorted(UIDS)), st.sampled_from(["hidden", "cleared"]))
PROCESSES = st.lists(PROCESS, max_size=4)


class _Account:
    user = "cw-verifier"

    def __init__(self, run_root: Path) -> None:
        self.run_root = run_root
        run_root.mkdir(parents=True)

    def exclusive(self):
        return contextlib.nullcontext()

    def require_idle(self) -> None:
        pass

    def remove(self, path: Path) -> None:
        pass


def _fake(patch: pytest.MonkeyPatch, processes) -> None:
    # pids above any kernel's pid_max: nothing real can be meant
    rows = [
        (50_000_000 + n, 50_000_000 + n, UIDS[who], None if env == "hidden" else set())
        for n, (who, env) in enumerate(processes)
    ]
    patch.setattr(confined, "_processes_with_environment", lambda: list(rows))
    patch.setattr(confined, "_account_uid", lambda name: UIDS[name])
    patch.setattr(confined, "_restricted", lambda: "")
    patch.setattr(confined, "CONFIRM_WAIT", 0)
    patch.setattr(survivor_argv, "note", lambda seen, pid: None)


@given(PROCESSES)
@example([("cw-verifier", "hidden")])  # the bug: not named, so its process was not counted
@example([("cw-verifier", "cleared")])
@example([("cw-bystander", "hidden")])
@example([])
def test_cleanup_keeps_an_attempt_while_the_verifier_account_runs(processes):
    held = any(who == "cw-verifier" for who, _env in processes)
    with tempfile.TemporaryDirectory() as made, pytest.MonkeyPatch.context() as patch:
        state = Path(made).resolve()
        (state / "verify-runs").mkdir()
        marker = state / "verify-runs" / ATTEMPT
        marker.write_text(proc_start.boot_mark())
        (state / "verify-scratch" / ATTEMPT).mkdir(parents=True)
        account = _Account(state / "acct")
        patch.setattr(Intake, "verifier_account", lambda self: account)
        _fake(patch, processes)

        out = verify_candidate.cleanup(Intake(state))

        want = {"cleaned": [], "kept": [ATTEMPT]} if held else {"cleaned": [ATTEMPT]}
        assert out == want, f"processes={processes}: {out}"
        assert marker.exists() is held


@given(PROCESSES, st.booleans())
@example([("cw-verifier", "hidden")], False)
@example([("cw-verifier", "cleared")], True)
@example([("cw-worker", "hidden")], True)
def test_recovery_looks_under_every_account_the_attempt_ran_as(processes, has_worker):
    ran_as = {"cw-verifier", *(["cw-worker"] if has_worker else [])}
    held = any(who in ran_as for who, _env in processes)
    with tempfile.TemporaryDirectory() as made, pytest.MonkeyPatch.context() as patch:
        top = Path(made).resolve()
        runs = top / "runs"
        runs.mkdir()
        ledger = OwnershipLedger(top / "own.sqlite")
        task_id = ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
        journal = Journal(top / "journal.sqlite")
        journal.record(task_id, ATTEMPT, "DISPATCHED", str(runs))
        worker = "cw-worker" if has_worker else ""
        journal.record(task_id, ATTEMPT, "WORKER_STARTED", unswept.RUN_AS + worker)
        ledger.set_status(task_id, "DISPATCHED")
        _fake(patch, processes)

        [done] = recovery.recover(
            ledger=ledger,
            notary=NO_NOTARY,
            journal=journal,
            run_root=runs,
            verifier_account=_Account(top / "acct"),  # type: ignore[arg-type]
        )

        drawn = f"processes={processes} worker={has_worker}: {done.detail!r}"
        assert done.new_status == "FAILED", drawn
        assert done.sweep_unavailable is held, drawn
        assert (ledger.unswept_attempt(task_id) is not None) is held, drawn

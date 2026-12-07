"""F04: locks, races, and crash recovery.

Family rule: after retry, concurrency, or a mid-operation crash, state is either
completed or recoverable: no residue, duplicate work, or starvation.

Source commits / PRs / Issues examined:
- 3a6fb6e0ce / #211 / #140: FIFO verifier-account lock tickets.
- 910c53a406 / #132 / #62: bounded verifier-account lock acquisition.
- c59e6251da / #163 / #140: derive the lock wait from verifier specs.
- 75a47dd9ec / #139 / #72: recovery must leave foreign-owned tasks alone.
- 4a6d1f323d / #172 / #171: remove P2P run directories after a crash.
- d5c3bdde7b / #181 / #173: rescan leftovers and never clean a journal-named
  run root outside the state's own root.
- f89f0727a8 / #245 / #243, #244: cancel-versus-dispatch and crash windows;
  not covered here because the pipeline's external worker handshake is not a
  small, fast property boundary.

The properties cover the six lock/recovery commits above. The remaining F04
members are not covered: ddc359a0ba, 619a34f2a7, 42d71ae99b, 7c61cd528a,
1fda276c7a, b4c8b09029, f424f48a97, 24d688d57e, 5dd17fede3, 8e1da67c6c,
299751af22, d70031ede8, d342e63c2d, and f89f0727a8. In particular, the P2P
binding commits concern static name-binding analysis rather than this family
rule's lock/recovery state transitions.
"""

from __future__ import annotations

import importlib
import math
import os
import re
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGET_MODULES = {
    "cairnwork.journal",
    "cairnwork.lock_queue",
    "cairnwork.ownership",
    "cairnwork.recovery",
    "cairnwork.verifier_account",
}


def _need(name: str) -> Any:
    """Load a target lazily; parent-only skips never hide transitive import failures."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if (
            name in _TARGET_MODULES
            and exc.name == name
            and os.environ.get("PROP_PARENT_MODE") == "1"
        ):
            pytest.skip(f"parent commit does not contain {name}")
        raise


def _ticket_names(queue_dir: Path) -> list[str]:
    return sorted(
        path.name
        for path in queue_dir.iterdir()
        if re.fullmatch(r"[0-9]{20}\.[0-9]+", path.name) or path.name.startswith(".tmp-")
    )


@settings(max_examples=25, deadline=None)
@given(st.lists(st.integers(min_value=0, max_value=5), min_size=2, max_size=6, unique=True))
def test_live_lock_tickets_advance_in_fifo_order_after_arbitrary_abandonment(
    release_order: list[int],
) -> None:
    """A stopped/cancelled waiter cannot let later tickets pass a live older waiter."""
    lock_queue = _need("cairnwork.lock_queue")
    ticket_order = sorted(release_order)
    rank = {ticket_id: index for index, ticket_id in enumerate(ticket_order)}
    active = set(range(len(ticket_order)))
    with tempfile.TemporaryDirectory(prefix="f04-ticket-") as tmp:
        queue_dir = Path(tmp) / "queue"
        contexts: list[Any] = []
        turns: list[Any] = []
        try:
            for _ in ticket_order:
                context = lock_queue.ticket(queue_dir, time.monotonic() + 5.0)
                turns.append(context.__enter__())
                contexts.append(context)
            for ticket_id in release_order:
                ready = [index for index in sorted(active) if turns[index]()]
                assert ready == [min(active)]
                index = rank[ticket_id]
                contexts[index].__exit__(None, None, None)
                active.remove(index)
            assert not _ticket_names(queue_dir)
        finally:
            for index in sorted(active):
                contexts[index].__exit__(None, None, None)


@settings(max_examples=25, deadline=None)
@given(st.integers(min_value=-10, max_value=100_000), st.floats(min_value=0, max_value=1e9))
def test_lock_wait_budget_is_bounded_and_monotone(spec_count: int, timeout: float) -> None:
    """Adding work never shortens its wait budget; every derived budget stays within policy."""
    account = _need("cairnwork.verifier_account")
    budget = account.lock_wait_seconds(spec_count, timeout)
    more_work = account.lock_wait_seconds(spec_count + 1, timeout)
    assert math.isfinite(budget)
    assert account.LOCK_TIMEOUT_SECONDS <= budget <= account.LOCK_WAIT_CAP_SECONDS
    assert more_work >= budget


@settings(max_examples=25, deadline=None)
@given(st.text(alphabet="0123456789abcdef", min_size=16, max_size=16))
def test_recovery_cleans_only_its_own_root_and_is_repeatable(attempt_suffix: str) -> None:
    """A crashed attempt's local residue is removed; a journal's foreign root stays untouched."""
    journal_module = _need("cairnwork.journal")
    ownership = _need("cairnwork.ownership")
    recovery = _need("cairnwork.recovery")
    attempt_id = f"a{attempt_suffix}"
    sweep = SimpleNamespace(gone=True, killed=0, listed=True, problem=lambda: None)
    with tempfile.TemporaryDirectory(prefix="f04-recovery-") as tmp:
        base = Path(tmp)
        local_root, foreign_root = base / "state-runs", base / "other-runs"
        local_root.mkdir()
        foreign_root.mkdir()
        local_residue = local_root / f"{attempt_id}-q-v0"
        foreign_residue = foreign_root / f"{attempt_id}-q-v0"
        local_residue.mkdir()
        foreign_residue.mkdir()
        (local_residue / "leftover").write_text("local")
        (foreign_residue / "sentinel").write_text("foreign")

        ledger = ownership.OwnershipLedger(base / "ownership.sqlite")
        record = ledger.bind("key", {"title": "recover"}, "cairnwork", "card").record
        journal = journal_module.Journal(base / "journal.sqlite")
        journal.record(record.task_id, attempt_id, "DISPATCHED", str(foreign_root))

        with (
            patch.object(recovery, "confirm_gone", return_value=sweep),
            patch.object(recovery.cleanup_sweep, "look_at", return_value=sweep),
        ):
            decisions = recovery.recover(
                ledger=ledger, notary=object(), journal=journal, run_root=local_root
            )
            again = recovery.recover(
                ledger=ledger, notary=object(), journal=journal, run_root=local_root
            )

        assert len(decisions) == 1
        assert decisions[0].new_status == "FAILED"
        assert "JOURNAL_RUN_ROOT_NOT_USED" in decisions[0].detail
        assert not local_residue.exists()
        assert (foreign_residue / "sentinel").read_text() == "foreign"
        assert not again
        assert ledger.get(task_id=record.task_id).status == "FAILED"


@settings(max_examples=25, deadline=None)
@given(st.sampled_from(["BOUND", "DISPATCHED"]), st.integers(min_value=1, max_value=5))
def test_recovery_preserves_foreign_tasks_across_retries(status: str, count: int) -> None:
    """Foreign-owned in-flight work remains recoverable and is never settled by this owner."""
    journal_module = _need("cairnwork.journal")
    ownership = _need("cairnwork.ownership")
    recovery = _need("cairnwork.recovery")
    with tempfile.TemporaryDirectory(prefix="f04-foreign-") as tmp:
        base = Path(tmp)
        ledger = ownership.OwnershipLedger(base / "ownership.sqlite")
        journal = journal_module.Journal(base / "journal.sqlite")
        records = []
        for index in range(count):
            record = ledger.bind(
                f"key-{index}", {"item": index}, "nexus-new", f"card-{index}"
            ).record
            if status == "DISPATCHED":
                ledger.set_status(record.task_id, "DISPATCHED")
            records.append(record)

        first = recovery.recover(
            ledger=ledger, notary=object(), journal=journal, run_root=base / "runs"
        )
        second = recovery.recover(
            ledger=ledger, notary=object(), journal=journal, run_root=base / "runs"
        )
        assert {decision.reason for decision in first} == {"FOREIGN_OWNER"}
        assert len(first) == count and len(second) == count
        assert all(ledger.get(task_id=record.task_id).status == status for record in records)

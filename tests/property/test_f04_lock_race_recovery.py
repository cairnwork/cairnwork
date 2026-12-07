"""F04: locks, races, and crash recovery.

Family rule: after retry, concurrency, or a mid-operation crash, state is either
completed or recoverable: no residue, duplicate work, or starvation.

Parent-mode results (M1, PROP_PARENT_MODE=1, each commit's parent): red on 16 of 21 members.
The recovery property (a crashed attempt's local residue is removed, a journal-named foreign
run root is left intact, a second recovery is a no-op) is red on the parents of 1fda276c7a,
b4c8b09029, f424f48a97, 24d688d57e, 8e1da67c6c, 5dd17fede3, 3a6fb6e0ce, 299751af22,
d5c3bdde7b, 4a6d1f323d, d70031ede8 and f89f0727a8. It is also red on the parents of the four
lock-wait commits (c59e6251da, 518592013c, 75a47dd9ec, 910c53a406), where the older recovery is
the cause and ``verifier_account.lock_wait_seconds`` is additionally absent, so those four are
not evidence for the lock-wait property itself.

Not covered (INEXPRESSIBLE; the bug is outside lock/recovery state transitions), 5 members:
static name-binding analysis (ddc359a0ba, 7c61cd528a), undecodable mount paths in the sweep
(619a34f2a7), agy worker wall-clock wait (42d71ae99b), failed-only unswept status (d342e63c2d).
Commits b4c8b09029, f424f48a97 and 24d688d57e are red by proximity: the recovery property fails
on their parents, but it was not shown that the failing branch is each commit's own fix.
"""

from __future__ import annotations

import importlib
import math
import os
import re
import tempfile
import time
from pathlib import Path
from typing import Any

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


@settings(max_examples=25, deadline=None, report_multiple_bugs=False)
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


@settings(max_examples=25, deadline=None, report_multiple_bugs=False)
@given(st.integers(min_value=-10, max_value=100_000), st.floats(min_value=0, max_value=1e9))
def test_lock_wait_budget_is_finite_and_monotone(spec_count: int, timeout: float) -> None:
    """Adding work never shortens its wait budget; the budget is a finite number."""
    account = _need("cairnwork.verifier_account")
    budget = account.lock_wait_seconds(spec_count, timeout)
    more_work = account.lock_wait_seconds(spec_count + 1, timeout)
    assert math.isfinite(budget) and math.isfinite(more_work)
    assert more_work >= budget
    floor = getattr(account, "LOCK_TIMEOUT_SECONDS", None)
    if floor is not None:
        assert budget >= floor
    cap = getattr(account, "LOCK_WAIT_CAP_SECONDS", None)
    if cap is not None:
        assert budget <= cap


@settings(max_examples=25, deadline=None, report_multiple_bugs=False)
@given(
    st.text(alphabet="0123456789abcdef", min_size=16, max_size=16),
    st.lists(st.sampled_from(list("vbpqreco")), min_size=1, max_size=5, unique=True),
)
def test_recovery_cleans_only_its_own_root_and_is_repeatable(
    attempt_suffix: str, tags: list[str]
) -> None:
    """A crashed attempt's local residue is removed; a journal-named foreign root stays intact."""
    journal_module = _need("cairnwork.journal")
    ownership = _need("cairnwork.ownership")
    recovery = _need("cairnwork.recovery")
    attempt_id = f"a{attempt_suffix}"
    with tempfile.TemporaryDirectory(prefix="f04-recovery-") as tmp:
        base = Path(tmp)
        local_root, foreign_root = base / "state-runs", base / "other-runs"
        local_root.mkdir()
        foreign_root.mkdir()
        local_dirs = [local_root / f"{attempt_id}-{tag}-v0" for tag in tags]
        foreign_dirs = [foreign_root / f"{attempt_id}-{tag}-v0" for tag in tags]
        for directory in (*local_dirs, *foreign_dirs):
            directory.mkdir()
            (directory / "leftover").write_text("x")

        ledger = ownership.OwnershipLedger(base / "ownership.sqlite")
        record = ledger.bind("key", {"title": "recover"}, "cairnwork", "card").record
        journal = journal_module.Journal(base / "journal.sqlite")
        journal.record(record.task_id, attempt_id, "DISPATCHED", str(foreign_root))

        recovery.recover(ledger=ledger, notary=object(), journal=journal, run_root=local_root)
        again = recovery.recover(
            ledger=ledger, notary=object(), journal=journal, run_root=local_root
        )

        outcome = {
            "local_removed": not any(directory.exists() for directory in local_dirs),
            "foreign_kept": all((directory / "leftover").exists() for directory in foreign_dirs),
            "repeat_is_noop": not again,
            "settled": ledger.get(task_id=record.task_id).status in {"FAILED", "COMPLETED"},
        }
        assert all(outcome.values()), outcome


@settings(max_examples=25, deadline=None, report_multiple_bugs=False)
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

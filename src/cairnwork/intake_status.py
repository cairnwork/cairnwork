"""Intake.status body, split out of intake.py (#1844: that file was at the 400-line cap)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from cairnwork.journal import Journal, no_evidence
from cairnwork.notary import Notary
from cairnwork.ownership import OwnershipLedger


def task_status(
    ledger: Callable[[], OwnershipLedger],  # built at each use, as self.ledger was
    journal: Callable[[], Journal],  # after ledger.get, so an unknown task never opens it
    notary: Callable[[], Notary],  # called only when a candidate exists, as before the move
    *,
    task_id: str | None = None,
    key: str | None = None,
) -> dict[str, Any]:
    """Intake.status: one task as the Gateway shows it (moved out of intake.py, size cap)."""
    record = ledger().get(task_id=task_id, idempotency_key=key)
    entries = journal().entries(record.task_id)
    attempt = entries[-1].attempt_id if entries else ""
    phases = [e for e in entries if e.attempt_id == attempt]
    candidates = [e.detail for e in phases if e.phase == "CANDIDATE"]
    verified = False
    if candidates:
        verdict = notary().verdict(record.task_id, attempt, expected_candidate=candidates[-1])
        verified = bool(verdict and verdict.verified)
    held = ledger().unswept_attempt(record.task_id)  # its processes are not shown gone
    return {
        "unswept": {"attempt_id": held.attempt_id, "last_refusal": held.refusal}
        if record.status in ("BOUND", "FAILED") and held
        else None,
        "task_id": record.task_id,
        "idempotency_key": record.idempotency_key,
        "owner": record.owner,
        "status": record.status,
        "attempt_id": attempt,
        "phase": phases[-1].phase if phases else "",
        "detail": phases[-1].detail if phases else "",
        "uncomparable": no_evidence(phases),  # journaled by the owner, never the log (#234)
        "candidate_commit": candidates[-1] if candidates else "",
        "core_verified": verified,
    }

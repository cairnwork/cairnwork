"""#1844 split: Intake.status reads the notary only when a candidate exists (as before the move)."""

from typing import Any

import pytest
from test_intake import intake, payload, repo  # noqa: F401 - fixtures

from cairnwork.intake import Intake


def test_status_of_a_task_without_a_candidate_does_not_open_the_notary(intake, repo, monkeypatch):  # noqa: F811
    out = intake.submit(payload(repo))

    def opened(self):
        pytest.fail("status opened the notary although no candidate was journaled")

    monkeypatch.setattr(Intake, "notary", property(opened))
    status = intake.status(task_id=out["task_id"])
    assert status["status"] == "BOUND" and status["core_verified"] is False


def test_status_of_an_unknown_task_does_not_open_the_journal(intake, monkeypatch):  # noqa: F811
    from cairnwork.ownership import OwnershipUnknown

    def opened(self):
        pytest.fail("status opened the journal for a task the ledger does not know")

    monkeypatch.setattr(Intake, "journal", property(opened))
    with pytest.raises(OwnershipUnknown):
        intake.status(task_id="no-such-task")


def test_status_builds_the_ledger_at_each_use_and_the_journal_in_between(intake, repo, monkeypatch):  # noqa: F811
    out = intake.submit(payload(repo))
    order: list[str] = []
    real_ledger: Any = Intake.ledger
    real_journal: Any = Intake.journal
    monkeypatch.setattr(
        Intake, "ledger", property(lambda self: (order.append("ledger"), real_ledger.fget(self))[1])
    )
    monkeypatch.setattr(
        Intake,
        "journal",
        property(lambda self: (order.append("journal"), real_journal.fget(self))[1]),
    )
    intake.status(task_id=out["task_id"])
    assert order == ["ledger", "journal", "ledger"]  # the order the method had before the move

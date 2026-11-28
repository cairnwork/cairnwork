"""#1844 split: Intake.status reads the notary only when a candidate exists (as before the move)."""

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

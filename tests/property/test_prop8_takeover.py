"""No takeover while a failed attempt's processes are unchecked (fab50aae2a)."""

import tempfile
from pathlib import Path
from typing import Any

import pytest
from conftest import commit_change, git
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

pytestmark = pytest.mark.sandbox

VERIFY = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),)
FILES = {
    "src/calc.py": "def add(a, b):\n    return a + b + 1\n",
    "tests/conftest.py": (
        "import sys, pathlib\n"
        "sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\n"
    ),
    "tests/test_calc.py": "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n",
}
FIXTURE_OK = [HealthCheck.function_scoped_fixture]


class _Died(BaseException):
    """The run dies while its worker runs: nothing in the pipeline catches this."""


class _DiesInWorker:
    run_as = ""
    isolated = False
    not_isolated_because = ""

    def run(self, workdir, task):
        raise _Died


@settings(max_examples=3, deadline=None, suppress_health_check=FIXTURE_OK)
@given(key=st.from_regex(r"[a-z]{3,8}", fullmatch=True))
def test_an_unswept_failed_task_cannot_be_superseded(repo, key):
    from cairnwork import confined
    from cairnwork.journal import Journal
    from cairnwork.notary import Notary
    from cairnwork.ownership import OwnershipLedger
    from cairnwork.pipeline import TaskSpec, run_task
    from cairnwork.recovery import recover

    if not (repo / "src").exists():
        commit_change(repo, FILES)
    base = git(repo, "rev-parse", "HEAD")
    spec = TaskSpec(key, "card", "fix add", "off by one", repo, base, ("src/calc.py",), VERIFY)
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        state = Path(temp).resolve()
        ledger = OwnershipLedger(state / "own.sqlite")
        notary, journal = Notary(state / "notary.sqlite"), Journal(state / "journal.sqlite")
        worker: Any = _DiesInWorker()
        # a dead process writes nothing more: drop what a ``finally`` would still record
        record, move = journal.record, ledger.set_status

        def unfinished(task_id, attempt_id, phase, *a, **k):
            if phase != "FINISHED":
                record(task_id, attempt_id, phase, *a, **k)

        def unmoved(task_id, status, *a, **k):
            if status != "FAILED":
                move(task_id, status, *a, **k)

        with pytest.MonkeyPatch.context() as dying, pytest.raises(_Died):
            dying.setattr(journal, "record", unfinished)
            dying.setattr(ledger, "set_status", unmoved)
            run_task(
                spec, ledger=ledger, notary=notary, journal=journal,
                worker=worker, run_root=state / "runs",
            )  # fmt: skip
        patch.setattr(confined, "_processes_with_environment", lambda: None)  # unreadable table
        stores: dict[str, Any] = {"ledger": ledger, "notary": notary, "journal": journal}
        (decision,) = recover(**stores, run_root=state / "runs")
        assert (decision.new_status, decision.sweep_unavailable) == ("FAILED", True), decision
        refused = ""
        try:
            ledger.set_status(decision.task_id, "SUPERSEDED")
        except Exception as exc:  # noqa: BLE001 - TakeoverRefused is new in this fix
            refused = type(exc).__name__
        assert refused == "TakeoverRefused", "a second attempt could start beside the old worker"

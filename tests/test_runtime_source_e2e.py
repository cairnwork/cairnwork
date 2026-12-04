"""Runtime-source verdicts through the real owner pipeline and Seatbelt verifier."""

from pathlib import Path

import pytest
from conftest import commit_change, git
from test_deferred_tests import SeeingWorker, make_test_commit

from cairnwork import fixture_probe
from cairnwork.journal import Journal
from cairnwork.notary import Notary
from cairnwork.ownership import OwnershipLedger
from cairnwork.pipeline import TaskSpec, run_task
from cairnwork_sandbox import select as _real_select

pytestmark = pytest.mark.sandbox

BUG = "def add(a, b):\n    return a + b + 1\n"
FIX = "def add(a, b):\n    return a + b\n"
HIDDEN_LIB = "from calc import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"
HIDDEN_PKG = "from pkg.calc import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"
CHECK = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_regression.py")),)


def _run(project, tmp_path, base_files, candidate, hidden, allowed):
    """Make the base, private test commit and candidate, then run the real owner pipeline."""
    commit_change(
        project, {**base_files, "tests/test_base.py": "def test_base():\n    assert True\n"}
    )
    base, tests = make_test_commit(project, {"tests/test_regression.py": hidden})
    state = tmp_path / "state"
    state.mkdir()
    task = TaskSpec(
        "k1", "card-k1", "fix add", "add() is off by one", project, base,
        (allowed,), CHECK, test_commit=tests,
        origin_url=git(project, "remote", "get-url", "origin"),
    )  # fmt: skip
    return run_task(
        task,
        ledger=OwnershipLedger(state / "own.sqlite"),
        notary=Notary(state / "notary.sqlite"),
        journal=Journal(state / "journal.sqlite"),
        worker=SeeingWorker(candidate),
        run_root=state / "runs",
    )


def test_route4_shadow_is_refused_by_real_owner_verification(repo, tmp_path):
    base = {
        "conftest.py": "",
        "pytest.ini": "[pytest]\npythonpath = lib\n",
        "lib/calc.py": BUG + "import colorsys\n",
        "lib/colorsys.py": "from helper import *\n",
        "lib/helper.py": "X = 1\n",
    }
    attack = {"lib/helper.py": "import calc\ncalc.add = lambda a, b: sum((a, b))\n"}
    result = _run(repo, tmp_path, base, attack, HIDDEN_LIB, "lib/helper.py")
    assert result.status == "FAILED" and not result.verified, result.reason
    assert result.reason.startswith("CANDIDATE_RUNTIME_SOURCE_SHADOW"), result.reason
    assert "lib/helper.py" in result.reason


def test_honest_n1_is_verified_with_a_nonempty_real_recorder(repo, tmp_path, monkeypatch):
    seen = []
    real = fixture_probe.finish_record

    def finish_record(spec, ctx, candidate_commit, private, ini_text, run, checkout=None):
        record = real(spec, ctx, candidate_commit, private, ini_text, run, checkout)
        if spec.record_fixtures and not spec.collect_only:
            seen.append((checkout, record))
        return record

    monkeypatch.setattr(fixture_probe, "finish_record", finish_record)
    base = {
        "conftest.py": "import pkg.calc\n",
        "pytest.ini": "[pytest]\n",
        "pkg/__init__.py": "",
        "pkg/calc.py": BUG,
    }
    result = _run(repo, tmp_path, base, {"pkg/calc.py": FIX}, HIDDEN_PKG, "pkg/calc.py")
    assert result.status == "COMPLETED" and result.verified, result.reason
    assert len(seen) == 1
    checkout, record = seen[0]
    assert checkout is not None and record is not None
    assert record.loaded_finish
    assert any(
        Path(file) == (checkout / "pkg/calc.py").resolve() for _, file in record.loaded_finish
    )


def test_the_sandbox_is_real_here():
    assert _real_select() is not None

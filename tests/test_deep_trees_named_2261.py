"""#2261: a directory that cannot be removed (a tree too deep for a Python that walks by recursion)
is named where the owner looks, and does not end the run or the clean-up of the others."""

import json
import re
import shutil
import types
from pathlib import Path
from typing import Any

import pytest
from test_deferred_tests import CHECK as DEFERRED_CHECK
from test_deferred_tests import REGRESSION, make_test_commit
from test_state_scratch_stays import CHECK
from verify_helpers import FIX, base_of, candidate, configure_origin

import cairnwork.verifiers as verifiers
from cairnwork import account_checkout, route
from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.run_scrub import close_private
from cairnwork.run_tags import DISCARD_MARK
from cairnwork.run_tree import discard_runs
from cairnwork.workers import agy_dispatch
from cairnwork.workspace import WorkspaceError

REAL = shutil.rmtree
CHECKS = {True: DEFERRED_CHECK, False: CHECK}
WRONG = "def add(a, b):\n    return a + b + 2\n"


@pytest.fixture
def too_deep(monkeypatch):
    """``too_deep(match)``: ``rmtree`` fails for every path that ``match`` accepts."""

    def install(match):
        def rmtree(path, *args, **kwargs):
            if match(path):
                raise RecursionError("maximum recursion depth exceeded")
            return REAL(path, *args, **kwargs)

        rmtree.avoids_symlink_attacks = REAL.avoids_symlink_attacks  # type: ignore[attr-defined]
        monkeypatch.setattr(shutil, "rmtree", rmtree)

    return install


@pytest.mark.parametrize("account", [None, types.SimpleNamespace(remove=lambda path: None)])
def test_a_checkout_that_stays_is_an_alert(tmp_path, capsys, too_deep, account):
    (work := tmp_path / "x.work").mkdir()
    too_deep(lambda path: path == work)
    verifiers._remove_checkout(work, "x", account)
    assert f"ALERT verifier cleanup: {work} was not removed" in capsys.readouterr().err


def test_a_staging_clone_that_stays_does_not_hide_the_reason(tmp_path, monkeypatch, too_deep):
    def fail(*_):
        raise WorkspaceError("the first reason")

    monkeypatch.setattr(account_checkout, "create_attempt_clone", fail)
    too_deep(lambda path: path.name == account_checkout.STAGE)
    with pytest.raises(WorkspaceError, match="the first reason"):
        account_checkout.make_account_checkout(None, "py", tmp_path, "0" * 40, tmp_path, "c")
    assert (tmp_path / account_checkout.STAGE).exists()


@pytest.mark.parametrize(("name", "said"), [("run", "was not removed"), ("", "not be closed")])
def test_a_private_directory_that_stays_is_an_alert(tmp_path, capsys, too_deep, name, said):
    private = tmp_path / "id-v0.abcd1234"
    (private / "run").mkdir(parents=True)
    private.chmod(0o750)
    too_deep(lambda path: path == private / name)
    close_private(private, None, discard=True)
    assert private.exists() and (private / "run").exists() is (name == "run")
    err = capsys.readouterr().err
    assert "ALERT verifier cleanup" in err and said in err


@pytest.mark.parametrize("line", ["cleanup failed: could not remove x", "another note"])
def test_the_runner_log_names_a_worker_clone_that_stays(state, monkeypatch, capsys, line):
    task = types.SimpleNamespace(card_hash="card")
    intake = types.SimpleNamespace(
        config=lambda: dict.fromkeys(("model", "agy", "verifier_python")), run_root=state,
        verifier_account=lambda: None, load_request=lambda task_id: task,
        ledger=None, notary=None, journal=None,
    )  # fmt: skip
    result = types.SimpleNamespace(status="FAILED", logs=[line])
    for name, stub in (
        ("_load", lambda: None), ("agy_dispatch", lambda config: None),
        ("replace", lambda task, **_: task), ("AgyWorker", lambda **_: None),
        ("run_bound_task", lambda *_, **__: result),
    ):  # fmt: skip
        monkeypatch.setattr(route, name, stub, raising=False)
    assert route._run(intake, "t") == {"status": "FAILED"}  # type: ignore[arg-type]
    err = capsys.readouterr().err
    assert err == (f"ALERT {line}\n" if line.startswith("cleanup") else "")


@pytest.mark.sandbox
def test_a_verify_runs_own_clone_that_stays_is_named_until_it_is_gone(
    project, state, monkeypatch, too_deep
):
    base, runs = base_of(project), Intake(state).run_root
    too_deep(lambda path: getattr(path, "parent", None) == runs and len(path.name) == 17)
    out = module.verify_candidate(
        Intake(state), repo=project, base=base, allowed_files=("src/calc.py",), verifiers=CHECK,
        candidate=candidate(project, base, {"src/calc.py": FIX}),
    )  # fmt: skip
    assert out["status"] == "VERIFIED", json.dumps(out, default=str)
    (name,) = (p.name for p in (state / "verify-runs").iterdir())
    assert (runs / name).exists()
    for _ in range(2):
        assert module.cleanup(Intake(state))["kept"] == [name]
    monkeypatch.undo()
    assert module.cleanup(Intake(state)) == {"cleaned": [name]} and not (runs / name).exists()


PRIVATE = re.compile(r"[\w-]+\.[a-z0-9_]{8}")


def _keeps_run(path):
    """The ``run/`` of a private directory, and that directory as long as it holds one."""
    path = Path(path)
    if path.name == "run":
        return bool(PRIVATE.fullmatch(path.parent.name))
    return bool(PRIVATE.fullmatch(path.name)) and (path / "run").exists()


@pytest.mark.sandbox
@pytest.mark.parametrize("deferred", [True, False], ids=["test-commit", "no-test-commit"])
@pytest.mark.parametrize(("code", "status"), [(FIX, "VERIFIED"), (WRONG, "FAILED")])
def test_no_removal_of_a_base_run_ends_the_verdict(
    project, state, too_deep, capsys, deferred, code, status
):
    """Every place that discards a run removes its directory a second time after ``close_private``;
    these runs reach the collection, base, replay, P2P and environment probes."""
    base = base_of(project)
    tests: dict[str, Any] = {}
    if deferred:
        _, commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
        tests = {"test_commit": commit}
        configure_origin(state, project)
    cand = candidate(project, base, {"src/calc.py": code})
    too_deep(_keeps_run)
    out = module.verify_candidate(
        Intake(state), repo=project, base=base, candidate=cand, allowed_files=("src/calc.py",),
        verifiers=CHECKS[deferred], **tests,
    )  # fmt: skip
    assert out["status"] == status, json.dumps(out, default=str)
    assert "ALERT verifier cleanup" in capsys.readouterr().err
    names = [sorted(c.name for c in p.iterdir()) for p in Intake(state).run_root.glob("*.*")]
    # nothing else of a base run stays; the discard's mark stays with run/ (#2273)
    assert names.count([DISCARD_MARK, "run"]) >= (3 if deferred else 1), names


def test_a_discarded_run_loses_its_logs_first_and_the_next_one_goes_too(tmp_path, too_deep):
    runs = []
    for name in ("one.abcd1234", "two.abcd1234"):
        (tmp_path / name / "run").mkdir(parents=True)
        (tmp_path / name / "guard").mkdir()
        (tmp_path / name / "guard" / "copy.txt").write_text("a hidden test")
        (log := tmp_path / name / "log.txt").write_text("a hidden test")
        runs.append(types.SimpleNamespace(log_path=str(log)))
    too_deep(lambda path: Path(path).name == "one.abcd1234")
    discard_runs(runs)
    assert sorted(p.name for p in tmp_path.rglob("*")) == [DISCARD_MARK, "one.abcd1234", "run"]


def test_every_discarded_run_goes_through_that_function():
    source = Path(route.__file__).parent
    direct = re.compile(r"rmtree\([^\n]*log_path")
    assert [p.name for p in source.rglob("*.py") if direct.search(p.read_text())] == []


def test_a_worker_run_that_stays_is_not_a_clean_sweep(tmp_path, monkeypatch, too_deep):
    done = types.SimpleNamespace(returncode=0, stdout=agy_dispatch.SWEEP_CLEAN + "\n")
    monkeypatch.setattr(agy_dispatch.subprocess, "run", lambda *_, **__: done)
    dispatch: Any = types.SimpleNamespace(run_as_user="worker")
    (root := tmp_path / "run-root").mkdir()
    too_deep(lambda path: Path(path) == root)
    assert agy_dispatch.sweep_worker_run(dispatch, str(root)) is False
    assert root.exists()

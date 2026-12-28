"""#2261: a directory that cannot be removed (a tree too deep for a Python that walks by recursion)
is named where the owner looks, and does not end the run or the clean-up of the others."""

import json
import shutil
import types

import pytest
from test_state_scratch_stays import CHECK
from verify_helpers import FIX, base_of, candidate

import cairnwork.verifiers as verifiers
from cairnwork import account_checkout, route
from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.run_scrub import close_private
from cairnwork.workspace import WorkspaceError

REAL = shutil.rmtree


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

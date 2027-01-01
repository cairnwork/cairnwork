"""#2042: a test commit whose source is missing or unreachable is refused before it is burned, on
the worker path and the verify path. A verify with a test commit on a broken base is refused
before the burn too. Each refusal leaves the commit unused, so a retry with the same one works."""

import json
import subprocess
import sys
from types import SimpleNamespace

import pytest
from conftest import commit_change, git
from test_deferred_tests import CHECK, REGRESSION, SeeingWorker, make_test_commit, run
from verify_helpers import FIX, candidate, configure_origin, make_mirror, verify

from cairnwork import gitprobe
from cairnwork import verify_candidate as vc
from cairnwork.deferred_store import DeferredStore
from cairnwork.intake import Intake

pytestmark = pytest.mark.sandbox
WORKER_FIX = {"src/calc.py": "def add(a, b):\n    return a + b\n"}
TC = "a" * 40
CRASH = "import nonexistent_xyz\ndef add(a, b):\n    return a + b + 1\n"  # base cannot import
PINNED_DELETE_STATUS = "UNCOMPARABLE"  # the base verdict (measured on 445a7014)
VERIFY_TESTS = (" ".join(CHECK[0][1]),)


@pytest.fixture
def worker_repo(repo):
    """The worker-path project of tests/test_deferred_tests.py, built the same way."""
    commit_change(
        repo,
        {
            "src/calc.py": "def add(a, b):\n    return a + b + 1\n",
            "tests/conftest.py": (
                "import sys, pathlib\n"
                "sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\n"
            ),
        },
    )
    return repo


def _store(tmp_path):
    """A deferred store that holds nothing: the test commit was never imported into it."""
    return DeferredStore.for_state(tmp_path / "state", None)


def _burnt(store, test_commit):
    return (store.used / test_commit).exists()


def test_worker_without_any_source_is_refused_before_the_worker_and_the_burn(worker_repo, tmp_path):
    base, test_commit = make_test_commit(worker_repo, {"tests/test_regression.py": REGRESSION})
    store, worker = _store(tmp_path), SeeingWorker(WORKER_FIX)
    # a relative remote: conftest fills origin_url only from an absolute or file:// remote
    origin = git(worker_repo, "remote", "get-url", "origin").strip()
    git(worker_repo, "remote", "set-url", "origin", "nowhere.git")
    result = run(
        worker_repo, tmp_path, base, test_commit, worker, origin_url=None, test_store=store
    )
    assert result.reason.startswith("TEST_ORIGIN_NOT_CONFIGURED"), result.reason
    assert not hasattr(worker, "saw_test"), "the worker ran before the source was checked"
    assert not _burnt(store, test_commit), "the test commit was burned"
    git(worker_repo, "remote", "set-url", "origin", origin)
    retry = run(
        worker_repo,
        tmp_path,
        base,
        test_commit,
        SeeingWorker(WORKER_FIX),
        key="k2",
        test_store=store,
    )  # origin_url now defaults to the repo's origin: same commit
    assert retry.status == "COMPLETED", retry.reason


def test_worker_with_an_unreachable_origin_is_refused_before_the_burn(worker_repo, tmp_path):
    base, test_commit = make_test_commit(worker_repo, {"tests/test_regression.py": REGRESSION})
    store, worker = _store(tmp_path), SeeingWorker(WORKER_FIX)
    dead = str(tmp_path / "gone.git")
    result = run(
        worker_repo, tmp_path, base, test_commit, worker, origin_url=dead, test_store=store
    )
    assert result.reason.startswith("TEST_ORIGIN_UNREACHABLE"), result.reason
    assert "gone.git" not in result.reason, "the origin address leaked into the reason"
    assert not hasattr(worker, "saw_test"), "the worker ran before origin was probed"
    assert not _burnt(store, test_commit), "the test commit was burned"
    retry = run(
        worker_repo,
        tmp_path,
        base,
        test_commit,
        SeeingWorker(WORKER_FIX),
        key="k2",
        test_store=store,
    )
    assert retry.status == "COMPLETED", retry.reason


def _verify_config(state, project, tmp_path, **extra):
    config = {"verifier_account": False, "mirror": str(make_mirror(project, tmp_path)), **extra}
    (state / "config.json").write_text(json.dumps(config))
    return config


def test_verify_with_an_unreachable_origin_is_refused_before_the_burn(project, state, tmp_path):
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    cand = candidate(project, base, {"src/calc.py": FIX})
    dead = tmp_path / "gone.git"
    config = _verify_config(state, project, tmp_path, origin_url=str(dead))
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=VERIFY_TESTS)
    assert code == 2 and out["error"] == "TEST_ORIGIN_UNREACHABLE", json.dumps(out)
    assert "status" not in out and out["tests_consumed"] is False, json.dumps(out)
    assert "gone.git" not in json.dumps(out), "the origin address leaked into the output"
    config["origin_url"] = git(project, "remote", "get-url", "origin").strip()
    (state / "config.json").write_text(json.dumps(config))
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=VERIFY_TESTS)
    assert code == 0 and out["status"] == "VERIFIED", json.dumps(out)  # same commit still usable


def test_verify_with_a_python_lacking_pytest_is_refused_before_the_burn(project, state, tmp_path):
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    cand = candidate(project, base, {"src/calc.py": FIX})
    venv = tmp_path / "venv"  # a venv with no pytest in it
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    config = _verify_config(state, project, tmp_path, verifier_python=str(venv / "bin" / "python"))
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=VERIFY_TESTS)
    assert code == 2 and out.get("error") == "TEST_RUNNER_UNAVAILABLE", json.dumps(out)
    assert "status" not in out and out["tests_consumed"] is False, json.dumps(out)
    config["verifier_python"] = sys.executable  # a python that has pytest: the same commit runs
    (state / "config.json").write_text(json.dumps(config))
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=VERIFY_TESTS)
    assert code == 0 and out["status"] == "VERIFIED", json.dumps(out)


def test_with_a_verifier_account_the_runner_is_probed_as_the_account_not_the_caller(
    project, state, tmp_path, monkeypatch
):
    """The real run is sudo -u the account: a caller-side ``import pytest`` would refuse a Python
    only the account can use. The account case is left to precheck (available() as the account)."""
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    cand = candidate(project, base, {"src/calc.py": FIX})
    venv = tmp_path / "venv"  # the caller cannot import pytest with it
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    python = str(venv / "bin" / "python")
    _verify_config(state, project, tmp_path, verifier_python=python)
    configure_origin(state, project)
    prechecked = []
    account = SimpleNamespace(python=None, run_root=tmp_path / "account-runs")
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    monkeypatch.setattr(vc, "precheck", lambda account, py: prechecked.append(py))

    def past_the_preburn_checks(*args, **kwargs):
        raise RuntimeError("past the pre-burn checks")

    monkeypatch.setattr(vc, "_scratch", past_the_preburn_checks)
    with pytest.raises(RuntimeError, match="past the pre-burn checks"):
        vc.verify_candidate(
            Intake(state), repo=project, base=base, candidate=cand,
            allowed_files=("src/calc.py",), verifiers=(("v", CHECK[0][1]),),
            test_commit=test_commit,
        )  # fmt: skip
    assert prechecked == [python]  # the account's probe ran, before the burn


class _Held:
    """A deferred store that holds the test commit."""

    def has(self, sha: str) -> bool:
        return True


def _task(origin, store):
    return SimpleNamespace(test_commit=TC, origin_url=origin, test_store=store)


def test_a_commit_the_store_holds_needs_no_probe_of_origin(monkeypatch, tmp_path):
    from cairnwork.preburn_source import source_problem

    def probed(*_args):
        raise AssertionError("origin probed although the store holds the commit")

    monkeypatch.setattr(gitprobe, "origin_reachable", probed)
    assert source_problem(_task(str(tmp_path / "gone.git"), _Held())) is None


def test_no_origin_and_no_stored_copy_is_not_configured():
    from cairnwork.preburn_source import source_problem

    problem = source_problem(_task(None, None))
    assert problem is not None
    code, detail = problem
    assert code == "TEST_ORIGIN_NOT_CONFIGURED"
    assert "origin_url" in detail and "import-tests" in detail
    assert "not consumed" in detail


def test_a_reachable_origin_is_a_source(tmp_path):
    from cairnwork.preburn_source import source_problem

    git(tmp_path, "init", "-q", "--bare", "origin.git")
    assert source_problem(_task(str(tmp_path / "origin.git"), None)) is None


def test_an_unreachable_origin_is_refused_without_its_address(tmp_path):
    from cairnwork.preburn_source import source_problem

    gone = str(tmp_path / "gone.git")
    problem = source_problem(_task(gone, None))
    assert problem is not None
    code, detail = problem
    assert code == "TEST_ORIGIN_UNREACHABLE"
    assert gone not in detail and "gone.git" not in detail  # git's text may carry credentials
    assert "not consumed" in detail and "origin_url" in detail


UNTARGETABLE = "tests/test_old.v2.py"  # matches test_*.py, but no verifier target can name it


def test_a_commit_deleting_an_untargetable_base_file_is_judged_not_refused(
    project, state, tmp_path
):
    """Deleted files need no target and are not P2P targets, so the pre-burn check must not refuse
    such a commit: the run is judged as before (its verdict is pinned here)."""
    base = commit_change(project, {UNTARGETABLE: "def test_old():\n    assert True\n"})
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION},
                                         delete=(UNTARGETABLE,))  # fmt: skip
    cand = candidate(project, base, {"src/calc.py": FIX})
    _verify_config(state, project, tmp_path)
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=VERIFY_TESTS)
    assert "error" not in out and out["tests_consumed"] is True, json.dumps(out)
    assert out["status"] == PINNED_DELETE_STATUS, json.dumps(out)


def test_verify_with_a_test_commit_and_a_base_crashing_at_import_is_verified(
    worker_repo, state, tmp_path
):
    """A legitimate fix: the base cannot import calc, the deferred test fails there, and the
    candidate fixes the import. Refusing it before the burn would be a regression (#2042). The
    the deferred test imports calc inside the function, so the base collects it and it fails."""
    base = commit_change(worker_repo, {"src/calc.py": CRASH})
    lazy = "def test_regression():\n    from calc import add\n    assert add(1, 1) == 2\n"
    base, test_commit = make_test_commit(worker_repo, {"tests/test_regression.py": lazy})
    cand = candidate(worker_repo, base, {"src/calc.py": FIX})
    _verify_config(state, worker_repo, tmp_path)
    code, out = verify(state, worker_repo, base, cand, "--test-commit", test_commit,
                       tests=VERIFY_TESTS)  # fmt: skip
    assert code == 0 and out["status"] == "VERIFIED", json.dumps(out)

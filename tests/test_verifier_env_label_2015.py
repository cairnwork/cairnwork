"""Issue #2015: candidate-only unusable runs get a clearer display label."""

import sys

import pytest
from conftest import commit_change, git

from cairnwork.verifiers import parse_verifier, run_verifiers
from cairnwork.verify_context import VerifyContext

LABEL = "candidate run unusable ("


@pytest.fixture
def verifier_project(repo):
    commit_change(
        repo,
        {
            "tests/test_ok.py": "def test_ok():\n    assert True\n",
            "tests/test_empty.py": "value = 1\n",
        },
    )
    return repo


def _run(repo, tmp_path, base, candidate, target, *, timeout=10):
    spec = parse_verifier("pytest", ["python3", "-m", "pytest", target])
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable, base_commit=base)
    return run_verifiers(ctx, candidate, (spec,), "r1", timeout=timeout, label_candidate=True)[0]


@pytest.mark.sandbox
def test_candidate_no_tests_label_keeps_main_verdict(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(repo, {"tests/test_added.py": "value = 1\n"})

    run = _run(repo, tmp_path, base, candidate, "tests/test_added.py")

    assert run.why.startswith(LABEL)
    assert "no tests" in run.why
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_candidate_collection_error_label_keeps_main_verdict(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(repo, {"tests/test_broken.py": "def test_broken(:\n    pass\n"})

    run = _run(repo, tmp_path, base, candidate, "tests/test_broken.py")

    assert run.why.startswith(LABEL)
    assert "collection error" in run.why
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_candidate_timeout_label_keeps_main_verdict(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(
        repo,
        {"tests/test_slow.py": "import time\ndef test_slow():\n    time.sleep(30)\n"},
    )

    run = _run(repo, tmp_path, base, candidate, "tests/test_slow.py", timeout=1)

    assert run.why.startswith(LABEL)
    assert "timeout" in run.why
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_exit_five_after_recorded_outcome_is_not_no_tests(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(
        repo,
        {
            "tests/test_exit.py": (
                "import pytest\ndef test_exit():\n    pytest.exit('done', returncode=5)\n"
            )
        },
    )
    run = _run(repo, tmp_path, base, candidate, "tests/test_exit.py")
    assert "no tests" not in run.why
    assert "collection error" not in run.why
    assert run.observation.passed is False


@pytest.mark.sandbox
@pytest.mark.parametrize("before", ["def test_a():\n    assert False\n", ""])
def test_a_process_that_ends_early_with_exit_five_is_not_no_tests(
    verifier_project, tmp_path, before
):
    """#2252: nothing was recorded, which does not mean that there were no tests."""
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    source = "import os\n" + before + "def test_b():\n    os._exit(5)\n"
    candidate = commit_change(repo, {"tests/test_early.py": source})
    run = _run(repo, tmp_path, base, candidate, "tests/test_early.py")
    assert run.returncode == 5 and "no tests" not in run.why
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_failed_outcome_suppresses_label(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(
        repo,
        {"tests/test_fail.py": "def test_fail():\n    assert False\n"},
    )
    run = _run(repo, tmp_path, base, candidate, "tests/test_fail.py")
    assert LABEL not in run.why


@pytest.mark.sandbox
def test_unknown_base_suppresses_label(verifier_project, tmp_path):
    repo = verifier_project
    candidate = git(repo, "rev-parse", "HEAD")
    run = _run(repo, tmp_path, None, candidate, "tests/test_empty.py")
    assert LABEL not in run.why


@pytest.mark.sandbox
def test_non_candidate_run_does_not_get_label(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(repo, {"tests/test_added.py": "value = 1\n"})
    spec = parse_verifier("pytest", ["python3", "-m", "pytest", "tests/test_added.py"])
    ctx = VerifyContext(repo, tmp_path / "runs", python=sys.executable, base_commit=base)
    run = run_verifiers(ctx, candidate, (spec,), "r1", timeout=10)[0]
    assert LABEL not in run.why


@pytest.mark.sandbox
def test_same_base_failure_keeps_old_label(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")

    run = _run(repo, tmp_path, base, base, "tests/test_empty.py")

    assert LABEL not in run.why
    assert run.observation.passed is False

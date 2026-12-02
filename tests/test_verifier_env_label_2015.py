"""Issue #2015: candidate-only unusable runs get a clearer display label."""

import sys

import pytest
from conftest import commit_change, git

from cairnwork.verifiers import parse_verifier, run_verifiers
from cairnwork.verify_context import VerifyContext

LABEL = "candidate made the run unusable (no tests / collection error / timeout)"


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
    return run_verifiers(ctx, candidate, (spec,), "r1", timeout=timeout)[0]


@pytest.mark.sandbox
def test_candidate_no_tests_label_keeps_main_verdict(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(repo, {"tests/test_added.py": "value = 1\n"})

    run = _run(repo, tmp_path, base, candidate, "tests/test_added.py")

    assert run.why.startswith(LABEL)
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_candidate_collection_error_label_keeps_main_verdict(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")
    candidate = commit_change(repo, {"tests/test_broken.py": "def test_broken(:\n    pass\n"})

    run = _run(repo, tmp_path, base, candidate, "tests/test_broken.py")

    assert run.why.startswith(LABEL)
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
    assert run.observation.passed is False


@pytest.mark.sandbox
def test_same_base_failure_keeps_old_label(verifier_project, tmp_path):
    repo = verifier_project
    base = git(repo, "rev-parse", "HEAD")

    run = _run(repo, tmp_path, base, base, "tests/test_empty.py")

    assert LABEL not in run.why
    assert run.observation.passed is False

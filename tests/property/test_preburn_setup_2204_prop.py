"""#2204 (Refs #2042): a setup fault that would surface only after the single-use test commit is
burned is refused before the burn, on the worker path and on the verify path."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import deferred_overlay as overlay
from cairnwork import pipeline_judge
from cairnwork import verify_candidate as vc
from cairnwork.deferred_store import USED_DIR, DeferredStore
from cairnwork.intake import Intake
from cairnwork.intake_request import IntakeRefused
from cairnwork.verify_candidate_checks import require_test_source

# origin_url as configured -> the refusal it earns when no stored copy exists (None: a source)
ORIGINS = {
    "unset": "TEST_ORIGIN_NOT_CONFIGURED",
    "missing": "TEST_ORIGIN_UNREACHABLE",
    "not-a-repository": "TEST_ORIGIN_UNREACHABLE",
    "reachable": None,
}
commits = st.text("0123456789abcdef", min_size=40, max_size=40)


def _git(cwd: Path, *args: str) -> str:
    command = ["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@e", *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


def _origin(root: Path, kind: str) -> str | None:
    if kind == "unset":
        return None
    path = root / "hidden-origin.git"
    if kind == "reachable":
        _git(root, "init", "-q", "--bare", "--template=", str(path))
    elif kind == "not-a-repository":
        path.mkdir()
    return str(path)


@settings(deadline=None)  # every example runs git
@given(st.sampled_from(["worker", "verify"]), st.sampled_from(sorted(ORIGINS)),
       st.booleans(), commits)  # fmt: skip
@example("worker", "unset", False, "a" * 40)
@example("worker", "missing", False, "a" * 40)
@example("worker", "reachable", False, "a" * 40)
@example("worker", "missing", True, "a" * 40)
@example("verify", "missing", False, "a" * 40)
@example("verify", "not-a-repository", False, "a" * 40)
def test_a_test_commit_with_no_source_is_refused_unburned(
    path: str, kind: str, held: bool, commit: str
) -> None:
    """Before the burn, a test commit is let through only if the store holds it or origin answers;
    otherwise it is refused by code, without the origin's address, and is not marked used."""
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        _git(root, "init", "-q", "--template=", "repo")
        (root / "state").mkdir(mode=0o700)
        store = DeferredStore.for_state(root / "state", None)
        if held:
            store.path.mkdir(mode=0o700)
            store.bundle(commit).write_bytes(b"")
        origin = _origin(root, kind)
        task = SimpleNamespace(
            repo=root / "repo", test_commit=commit, origin_url=origin, test_store=store
        )
        refusal = None
        try:
            if path == "worker":
                pipeline_judge.tests_unused(task, claim=False)
            else:
                require_test_source(task)
        except (IntakeRefused, overlay.TestCommitRejected) as exc:
            refusal = exc
        expected = None if held else ORIGINS[kind]
        assert (refusal.code if refusal else None) == expected
        if refusal and origin:
            assert "hidden-origin" not in str(refusal)
        assert not (store.used / commit).exists()


class _PastPreburn(Exception):
    """Raised where verify_candidate starts the work that follows the burn checks."""


def _past_preburn(*_args, **_kwargs):
    raise _PastPreburn


def _python(root: Path, has_pytest: bool) -> str:
    if has_pytest:
        return sys.executable
    venv = root / "venv"  # a real interpreter that cannot import pytest
    subprocess.run([sys.executable, "-m", "venv", "--without-pip", str(venv)], check=True)
    return str(venv / "bin" / "python")


def _project(root: Path) -> tuple[Path, str, str]:
    """A repository with a base commit and one candidate commit on it."""
    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "--template=")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    _git(repo, "add", "tests")
    commits_made = []
    for text in ("x = 1\n", "x = 2\n"):
        (repo / "a.py").write_text(text)
        _git(repo, "add", "a.py")
        _git(repo, "commit", "-q", "-m", "c")
        commits_made.append(_git(repo, "rev-parse", "HEAD"))
    return repo, commits_made[0], commits_made[1]


@settings(deadline=None)  # every example runs git
@given(st.booleans(), st.sampled_from(sorted(ORIGINS)), commits)
@example(False, "reachable", "a" * 40)
@example(True, "missing", "a" * 40)
@example(True, "reachable", "a" * 40)
def test_verify_refuses_a_setup_fault_before_the_work_that_burns(
    has_pytest: bool, kind: str, commit: str
) -> None:
    """verify_candidate with a test commit reaches the post-check work only with a source and a
    Python that imports pytest; otherwise it raises the refusal and the commit stays unused."""
    with tempfile.TemporaryDirectory() as temp, pytest.MonkeyPatch.context() as patch:
        root = Path(temp).resolve()
        repo, base, candidate = _project(root)
        state = root / "state"
        state.mkdir(mode=0o700)
        config = {"verifier_account": False, "verifier_python": _python(root, has_pytest)}
        if origin := _origin(root, kind):
            config["origin_url"] = origin
        (state / "config.json").write_text(json.dumps(config))
        (state / "ACCEPTING").touch()
        patch.setattr(vc, "_scratch", _past_preburn)
        expected = ORIGINS[kind] or (None if has_pytest else "TEST_RUNNER_UNAVAILABLE")
        outcome = pytest.raises(IntakeRefused if expected else _PastPreburn)
        check = ("python3", "-m", "pytest", "-q", "tests/test_a.py")
        with outcome as raised:
            vc.verify_candidate(
                Intake(state), repo=repo, base=base, candidate=candidate, allowed_files=("a.py",),
                verifiers=(("v", check),), test_commit=commit,
            )  # fmt: skip
        if expected:
            assert isinstance(raised.value, IntakeRefused) and raised.value.code == expected
        assert not (state / USED_DIR / commit).exists()

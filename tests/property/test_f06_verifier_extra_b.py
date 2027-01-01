"""Second half of test_f06_verifier_extra.py (split to stay under the 400-line size cap)."""

from __future__ import annotations

import importlib
import inspect
import os
import string
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_NAME = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=10)


def _need(module: str) -> None:
    """Import lazily; only parent-mode absence of the target module or its package may skip."""
    try:
        importlib.import_module(module)
    except ModuleNotFoundError as exc:
        missing = exc.name
        belongs = missing == module or (missing is not None and module.startswith(f"{missing}."))
        if os.environ.get("PROP_PARENT_MODE") == "1" and belongs:
            pytest.skip(f"parent mode lacks target module {module}")
        raise


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


def _stale_error(run_root: Path, candidate_tree: Path) -> str | None:
    """stale_run_error as the bug parents spell it: older ones take no candidate tree."""
    from cairnwork import run_scrub

    account = SimpleNamespace(run_root=run_root, user="acct", python="python3")
    if "candidate_tree" in inspect.signature(run_scrub.stale_run_error).parameters:
        return run_scrub.stale_run_error(account, candidate_tree)
    # Deliberate old-signature call: this branch runs only when the parent lacks candidate_tree.
    return run_scrub.stale_run_error(account)  # pyright: ignore[reportCallIssue]


@settings(max_examples=25, deadline=None)
@given(
    extra=st.sampled_from([0o020, 0o002, 0o022, 0o070, 0o007, 0o077]),
    base=st.sampled_from([0o700, 0o750, 0o755]),
)
def test_account_run_root_writable_by_group_or_others_is_never_accepted(
    extra: int, base: int
) -> None:
    """141bd1ad84 (#437 E): rmtree(root/private/run) follows a swapped private link."""
    _need("cairnwork.run_scrub")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "run-root"
        tree = Path(tmp) / "candidate"
        root.mkdir()
        tree.mkdir()
        try:
            os.chmod(root, base | extra)
            assert _stale_error(root, tree) is not None, oct(base | extra)
        finally:
            os.chmod(root, 0o700)
        os.chmod(root, base)
        try:
            assert _stale_error(root, tree) is None, oct(base)
        finally:
            os.chmod(root, 0o700)


@settings(max_examples=25, deadline=None)
@given(depth=st.lists(_NAME, min_size=0, max_size=3))
def test_account_run_root_inside_the_candidate_tree_is_never_accepted(depth: list[str]) -> None:
    """e9e47c642c (#437 R4): a run root under the candidate tree lets the candidate reach it."""
    _need("cairnwork.run_scrub")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "candidate"
        root = tree.joinpath(*depth, "run-root")
        root.mkdir(parents=True)
        os.chmod(root, 0o700)
        assert _stale_error(root, tree) is not None


@settings(max_examples=25, deadline=None)
@given(
    kind=st.sampled_from(["dangling_symlink", "file", "dir", "symlink_to_file"]),
    commit=st.text(alphabet="0123456789abcdef", min_size=40, max_size=40),
)
def test_a_used_test_commit_marker_of_any_kind_is_never_read_as_unused(
    kind: str, commit: str
) -> None:
    """148ab7fc2a (#234): the burn pre-check looks the marker up with lstat, not exists()."""
    _need("cairnwork.verify_candidate")
    from cairnwork import verify_candidate
    from cairnwork.deferred_tests import TestCommitRejected

    used_dir = getattr(verify_candidate, "USED_DIR", "verify-used-tests")
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        (state / used_dir).mkdir(mode=0o700)
        marker = state / used_dir / commit
        intake = cast(Any, SimpleNamespace(state=state))
        verify_candidate._burn(intake, commit, record=False)  # pyright: ignore
        if kind == "dangling_symlink":
            os.symlink(state / "missing-target", marker)
        elif kind == "file":
            marker.write_text("")
        elif kind == "dir":
            marker.mkdir()
        else:
            (state / "target").write_text("")
            os.symlink(state / "target", marker)
        try:
            verify_candidate._burn(intake, commit, record=False)  # pyright: ignore
        except TestCommitRejected as exc:
            assert exc.code == "TEST_COMMIT_ALREADY_EXPOSED", exc.code
        else:
            raise AssertionError(f"a {kind} marker was read as an unused test commit")


@settings(max_examples=4, deadline=None)
@given(stem=st.text(alphabet=string.ascii_lowercase, min_size=6, max_size=10))
def test_tracked_root_module_is_allowed_only_when_it_shadows_nothing(stem: str) -> None:
    """49dfd6d236 (#115): a base-tracked root module with a fresh name is not protected input;
    one that shadows a standard-library module, or is untracked, stays protected."""
    _need("cairnwork.verifier_spec")
    import sys

    from cairnwork.verifier_spec import protected_verifier_inputs

    fresh = f"zq{stem}.py"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        (repo / fresh).write_text("x = 1\n")
        (repo / "json.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        extra: dict[str, Any] = {}
        accepted = inspect.signature(protected_verifier_inputs).parameters
        if {"repo", "base_commit", "python"} <= set(accepted):
            extra = {"repo": repo, "base_commit": base, "python": sys.executable}
        paths = (fresh, "json.py", "untracked_zq.py")
        protected = protected_verifier_inputs(paths, **extra)
        assert fresh not in protected, protected
        assert "json.py" in protected, protected
        assert "untracked_zq.py" in protected, protected


@settings(max_examples=10, deadline=None)
@given(stem=st.text(alphabet=string.ascii_lowercase, min_size=4, max_size=10))
def test_a_conftest_import_that_loads_a_file_the_test_commit_changes_is_refused(stem: str) -> None:
    """49079f2daa (#924): even an unchanged conftest may not import a changed file."""
    _need("cairnwork.conftest_check")
    from cairnwork.conftest_check import check_conftests
    from cairnwork.deferred_overlay import TestCommitRejected

    module = f"zq{stem}"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        (repo / "conftest.py").write_text(f"import {module}\n")
        (repo / f"{module}.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / f"{module}.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "tests")
        test_commit = _git(repo, "rev-parse", "HEAD")
        refusal: BaseException | None = None
        try:
            check_conftests(repo, base, test_commit, [f"{module}.py"])
        except Exception as exc:  # noqa: BLE001 - only the refusal type is the property
            refusal = exc
        assert isinstance(refusal, TestCommitRejected), repr(refusal)

"""C1 gaps in the deferred store: refusal codes and reasons, argv, modes and private paths."""

import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from test_deferred_store import make_bundle, used_dir
from test_deferred_store import store as store  # noqa: F401 - fixture
from test_deferred_tests import REGRESSION
from test_deferred_tests import project as project  # noqa: F401 - fixture

import cairnwork.deferred_store as ds
from cairnwork.deferred_store import DeferredStore, consume
from cairnwork.deferred_tests import TestCommitRejected as Rejected
from cairnwork.gitcmd import GitCommandError

SHA = "a" * 40


def shown(err: pytest.ExceptionInfo[Rejected]) -> str:
    return str(err.value)


def spy_git(monkeypatch) -> list[tuple[Path, tuple[str, ...]]]:
    """Record every run_git call of the store and run it for real."""
    calls: list[tuple[Path, tuple[str, ...]]] = []
    real = ds.run_git

    def run(repo, *args, **kwargs):
        calls.append((repo, args))
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(ds, "run_git", run)
    return calls


def fail_git_on(monkeypatch, word: str, cause: BaseException | None = None) -> None:
    """Make the run_git call whose arguments contain ``word`` fail like a git refusal."""
    real = ds.run_git

    def run(repo, *args, **kwargs):
        if word in args:
            exc = GitCommandError("boom")
            exc.__cause__ = cause
            raise exc
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(ds, "run_git", run)


def held(store, project, tmp_path, name="supplied"):
    _base, sha, bundle = make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path, name)
    store.import_bundle(project, bundle, used_dir(store))
    return sha


def test_an_invalid_commit_id_is_refused_with_its_code_and_reason(tmp_path):
    with pytest.raises(Rejected) as err:
        consume(tmp_path / "used", "nope", record=True)
    assert err.value.code == "TEST_COMMIT_INVALID"
    assert shown(err) == "TEST_COMMIT_INVALID: not a 40-hex commit id"
    with pytest.raises(Rejected) as err:
        DeferredStore(tmp_path).bundle("nope")
    assert shown(err) == "TEST_COMMIT_INVALID: not a 40-hex commit id"


def test_the_used_directory_is_private_and_reusable(tmp_path):
    used = tmp_path / "used"
    old = os.umask(0)
    try:
        consume(used, SHA, record=True)
        consume(used, "b" * 40, record=True)  # the directory exists already: not an error
    finally:
        os.umask(old)
    assert used.stat().st_mode & 0o777 == 0o700
    assert (used / SHA).stat().st_mode & 0o777 == 0o600
    assert (used / ("b" * 40)).stat().st_mode & 0o777 == 0o600


def test_a_used_commit_is_refused_with_its_code_and_hint(tmp_path):
    used = tmp_path / "used"
    consume(used, SHA, record=True)
    for record in (True, False):
        with pytest.raises(Rejected) as err:
            consume(used, SHA, record=record)
        assert err.value.code == "TEST_COMMIT_ALREADY_EXPOSED"
        assert shown(err) == "TEST_COMMIT_ALREADY_EXPOSED: push a new test commit"


def test_a_marker_that_is_a_dangling_symlink_is_never_followed(tmp_path):
    used = tmp_path / "used"
    used.mkdir(mode=0o700)
    victim = tmp_path / "victim"
    (used / SHA).symlink_to(victim)
    with pytest.raises(Rejected) as err:
        consume(used, SHA, record=True)
    assert err.value.code == "TEST_COMMIT_ALREADY_EXPOSED"
    assert (used / SHA).is_symlink()
    assert not victim.exists()


def test_the_store_directory_checks_name_their_reason(tmp_path):
    missing = tmp_path / "gone"
    with pytest.raises(Rejected) as err:
        DeferredStore(missing).check_dir()
    assert err.value.code == "TEST_STORE_UNSAFE"
    assert shown(err).startswith(f"TEST_STORE_UNSAFE: {missing}: ")
    assert "No such file" in shown(err)

    plain = tmp_path / "plain"
    plain.write_text("x")
    with pytest.raises(Rejected) as err:
        DeferredStore(plain).check_dir()
    assert shown(err) == f"TEST_STORE_UNSAFE: {plain} is not our directory"

    open_dir = tmp_path / "open"
    open_dir.mkdir()
    open_dir.chmod(0o750)
    with pytest.raises(Rejected) as err:
        DeferredStore(open_dir).check_dir()
    assert shown(err) == f"TEST_STORE_UNSAFE: {open_dir} must be mode 0700"


def test_a_directory_of_another_user_is_refused_even_with_a_safe_mode(tmp_path, monkeypatch):
    path = tmp_path / "deferred-tests"
    path.mkdir(mode=0o700)
    real_uid = os.getuid()
    monkeypatch.setattr(ds.os, "getuid", lambda: real_uid + 1)
    with pytest.raises(Rejected) as err:
        DeferredStore(path).check_dir()
    assert shown(err) == f"TEST_STORE_UNSAFE: {path} is not our directory"


def test_has_ignores_a_symlink_that_points_to_a_real_bundle(store, project, tmp_path):  # noqa: F811
    sha = held(store, project, tmp_path)
    moved = tmp_path / "moved.bundle"
    store.bundle(sha).rename(moved)
    store.bundle(sha).symlink_to(moved)
    assert moved.is_file() and store.has(sha) is False


def test_the_strict_gate_reads_the_commit_it_is_asked_about(store, project, tmp_path):  # noqa: F811
    sha = held(store, project, tmp_path)
    strict = DeferredStore(store.path, required=True)
    strict.require_imported(sha)
    other = "c" * 40
    with pytest.raises(Rejected) as err:
        strict.require_imported(other)
    assert shown(err) == f"TEST_COMMIT_NOT_IMPORTED: {other}"
    loose = DeferredStore(store.path)
    loose.require_imported(other)  # absent in auto mode: left to the clone
    store.path.chmod(0o755)
    with pytest.raises(Rejected):
        loose.require_imported(sha)
    loose.require_imported(other)  # still no check for an absent commit
    with pytest.raises(Rejected):
        strict.require_imported(sha)


def test_a_missing_commit_names_itself_in_every_reader(store, tmp_path):  # noqa: F811
    for call in (
        lambda: store.parent(SHA, tmp_path),
        lambda: store.fetch_into(tmp_path, SHA),
    ):
        with pytest.raises(Rejected) as err:
            call()
        assert shown(err) == f"TEST_COMMIT_NOT_IMPORTED: {SHA}"


def test_parent_reads_the_bundle_quietly_without_tags_in_a_private_scratch(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    sha = held(store, project, tmp_path)
    calls = spy_git(monkeypatch)
    store.parent(sha, project)
    scratch_calls = [c for c in calls if c[1][:1] == ("fetch",)]
    assert len(scratch_calls) == 1
    repo, args = scratch_calls[0]
    assert repo.parent == store.path
    assert args == (
        "fetch",
        "--quiet",
        "--no-tags",
        str(store.bundle(sha)),
        f"{ds.HEAD_REF}:{ds.HEAD_REF}",
    )


def test_a_failing_stored_bundle_is_ours_not_the_issues(store, project, tmp_path, monkeypatch):  # noqa: F811
    sha = held(store, project, tmp_path)
    seen: list[Any] = []
    monkeypatch.setattr(ds, "storage_exhausted", lambda *d: seen.append(d) or False)
    fail_git_on(monkeypatch, "fetch")
    with pytest.raises(OSError, match="Cairnwork could not run git: GIT_COMMAND_FAILED: boom"):
        store.parent(sha, project)
    assert seen == [(Path(tempfile.gettempdir()), store.path)]
    seen.clear()
    with pytest.raises(OSError, match="Cairnwork could not run git"):
        store.fetch_into(project, sha)
    assert seen == [(Path(tempfile.gettempdir()), store.path)]


def test_a_stored_bundle_with_two_parents_in_the_log_is_not_ours_to_hide(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    sha = held(store, project, tmp_path)
    seen: list[Any] = []
    monkeypatch.setattr(ds, "storage_exhausted", lambda *d: seen.append(d) or True)
    fail_git_on(monkeypatch, "rev-list")
    with pytest.raises(OSError, match="Cairnwork storage failure: GIT_COMMAND_FAILED: boom"):
        store.parent(sha, project)
    assert seen == [(Path(tempfile.gettempdir()), store.path)]


def test_fetch_into_runs_both_fetches_quietly_without_tags(store, project, tmp_path, monkeypatch):  # noqa: F811
    sha = held(store, project, tmp_path)
    calls = spy_git(monkeypatch)
    store.fetch_into(project, sha)
    fetches = [c for c in calls if c[1][:1] == ("fetch",)]
    assert len(fetches) == 2
    inside, outside = fetches
    assert inside[0].parent == store.path
    assert inside[1] == ("fetch", "--quiet", "--no-tags", str(store.bundle(sha)), ds.HEAD_REF)
    assert outside[0] == project
    assert outside[1] == ("fetch", "--quiet", "--no-tags", str(store.bundle(sha)), ds.HEAD_REF)


def test_a_commit_that_does_not_arrive_is_cairnworks_error_with_the_reason(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    sha = held(store, project, tmp_path)
    monkeypatch.setattr(ds, "commit_present", lambda *_a: False)
    with pytest.raises(OSError) as err:
        store.fetch_into(project, sha)
    assert (
        str(err.value)
        == "Cairnwork could not run git: GIT_COMMAND_FAILED: fetched test commit is absent"
    )


def test_a_repo_that_is_no_repository_is_refused_with_its_path(store, project, tmp_path):  # noqa: F811
    sha = held(store, project, tmp_path)
    nowhere = tmp_path / "nowhere"
    nowhere.mkdir()
    git(tmp_path, "init", "-q", str(tmp_path / "elsewhere"))
    with pytest.raises(Rejected) as err:
        store.fetch_into(nowhere, sha)
    assert err.value.code == "TEST_COMMIT_UNREADABLE"
    assert shown(err).startswith(f"TEST_COMMIT_UNREADABLE: {nowhere}: ")

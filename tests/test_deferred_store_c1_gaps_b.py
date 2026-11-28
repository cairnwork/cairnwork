"""C1 gaps in DeferredStore.import_bundle: refusal codes and reasons, argv and failure paths."""

import subprocess
import tempfile
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from test_deferred_store import make_bundle, used_dir
from test_deferred_store import store as store  # noqa: F401 - fixture
from test_deferred_store_c1_gaps import spy_git
from test_deferred_tests import REGRESSION
from test_deferred_tests import project as project  # noqa: F401 - fixture

import cairnwork.deferred_store as ds
from cairnwork.deferred_store import DeferredStore
from cairnwork.deferred_tests import TestCommitRejected as Rejected
from cairnwork.gitcmd import GitCommandError


def supplied(project, tmp_path, name="supplied"):
    return make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path, name)


def refused(store, project, bundle) -> Rejected:
    with pytest.raises(Rejected) as err:
        store.import_bundle(project, bundle, used_dir(store))
    return err.value


def test_a_bundle_with_two_heads_is_refused_with_its_reason(store, project, tmp_path):  # noqa: F811
    base, sha, bundle = supplied(project, tmp_path)
    work = tmp_path / "author-supplied"
    git(work, "update-ref", "refs/heads/u", sha)
    git(
        work,
        "bundle",
        "create",
        str(tmp_path / "two.bundle"),
        "refs/heads/t",
        "refs/heads/u",
        f"^{base}",
    )
    err = refused(store, project, tmp_path / "two.bundle")
    assert err.code == "TEST_BUNDLE_SHAPE"
    assert str(err) == "TEST_BUNDLE_SHAPE: exactly one head is required"


def test_a_head_that_is_not_a_ref_is_refused(store, project, tmp_path, monkeypatch):  # noqa: F811
    _base, sha, bundle = supplied(project, tmp_path)
    real = ds.run_git

    def run(repo, *args, **kwargs):
        if args[:2] == ("bundle", "list-heads"):
            return f"{sha} stray\n"
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(ds, "run_git", run)
    err = refused(store, project, bundle)
    assert str(err) == "TEST_BUNDLE_SHAPE: unexpected head name"


def test_a_bundle_whose_head_is_named_head_is_accepted(store, project, tmp_path):  # noqa: F811
    base, sha, _bundle = supplied(project, tmp_path)
    work = tmp_path / "author-supplied"
    git(work, "checkout", "-q", "--detach", sha)
    named = tmp_path / "head.bundle"
    git(work, "bundle", "create", str(named), "HEAD", f"^{base}")
    assert store.import_bundle(project, named, used_dir(store)) == sha


def test_a_head_that_is_not_a_commit_is_refused(store, project, tmp_path):  # noqa: F811
    base, sha, _bundle = supplied(project, tmp_path)
    work = tmp_path / "author-supplied"
    git(work, "-c", "user.email=t@e", "-c", "user.name=t", "tag", "-a", "-m", "x", "tagged", sha)
    odd = tmp_path / "tag.bundle"
    git(work, "bundle", "create", str(odd), "refs/tags/tagged", f"^{base}")
    err = refused(store, project, odd)
    assert str(err) == "TEST_BUNDLE_SHAPE: the head is not a commit"


def test_a_parent_that_is_not_in_the_mirror_is_refused(store, project, tmp_path):  # noqa: F811
    _base, _sha, bundle = supplied(project, tmp_path)
    other = tmp_path / "other"
    git(tmp_path, "init", "-q", str(other))
    err = refused(store, other, bundle)
    assert err.code in {"TEST_COMMIT_NOT_ON_BASE", "TEST_COMMIT_UNREADABLE"}


def test_an_already_known_commit_is_refused_with_the_reason(store, project, tmp_path):  # noqa: F811
    _base, sha, bundle = supplied(project, tmp_path)
    used = used_dir(store)
    used.mkdir(mode=0o700)
    (used / sha).touch()
    err = refused(store, project, bundle)
    assert err.code == "TEST_COMMIT_ALREADY_EXPOSED"
    assert str(err) == "TEST_COMMIT_ALREADY_EXPOSED: burned by an earlier run"
    (used / sha).unlink()
    git(project, "fetch", "-q", str(bundle), "refs/heads/t")
    err = refused(store, project, bundle)
    assert str(err) == "TEST_COMMIT_ALREADY_EXPOSED: already in the mirror"


def test_importing_twice_says_it_is_already_imported(store, project, tmp_path):  # noqa: F811
    _base, sha, bundle = supplied(project, tmp_path)
    store.import_bundle(project, bundle, used_dir(store))
    assert store.has(sha)
    err = refused(store, project, bundle)
    assert err.code == "TEST_BUNDLE_EXISTS"
    assert str(err) == "TEST_BUNDLE_EXISTS: already imported"


def test_the_stored_bundle_is_built_in_the_store_and_leaves_no_temp_file(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    base, sha, bundle = supplied(project, tmp_path)
    calls = spy_git(monkeypatch)
    made: list[str] = []
    real = tempfile.mkstemp

    def mkstemp(*args: Any, **kwargs: Any):
        fd, name = real(*args, **kwargs)
        made.append(name)
        assert Path(kwargs["dir"]) == store.path
        assert kwargs["prefix"] == ".import-" and kwargs["suffix"] == ".bundle"
        return fd, name

    monkeypatch.setattr(ds.tempfile, "mkstemp", mkstemp)
    store.import_bundle(project, bundle, used_dir(store))
    creates = [c for c in calls if c[1][:2] == ("bundle", "create")]
    assert len(creates) == 1
    assert creates[0][1] == ("bundle", "create", "-q", made[0], ds.HEAD_REF, f"^{base}")
    assert not Path(made[0]).exists()
    assert sorted(p.name for p in store.path.iterdir()) == [f"{sha}.bundle"]
    fetches = [c for c in calls if c[1][:1] == ("fetch",)]
    assert fetches[0][1] == (
        "fetch",
        "--quiet",
        "--no-tags",
        str(bundle),
        f"refs/heads/t:{ds.HEAD_REF}",
    )
    listing = [c for c in calls if c[1][:2] == ("bundle", "list-heads")]
    assert listing[0][1] == ("bundle", "list-heads", str(bundle))


def test_a_git_refusal_on_the_supplied_bundle_is_the_issues_and_names_the_cause(
    store,
    project,
    tmp_path,  # noqa: F811
):
    junk = tmp_path / "junk.bundle"
    junk.write_text("not a bundle")
    err = refused(store, project, junk)
    assert err.code == "TEST_COMMIT_UNREADABLE"
    assert str(err).startswith("TEST_COMMIT_UNREADABLE: ")


def test_a_failing_cat_file_or_log_in_the_scratch_is_ours(store, project, tmp_path, monkeypatch):  # noqa: F811
    _base, _sha, bundle = supplied(project, tmp_path)
    real = ds.run_git
    for word in ("cat-file", "rev-list"):

        def run(repo, *args, _w=word, **kwargs):
            if _w in args:
                raise GitCommandError("boom")
            return real(repo, *args, **kwargs)

        monkeypatch.setattr(ds, "run_git", run)
        monkeypatch.setattr(ds, "storage_exhausted", lambda *d: False)
        with pytest.raises(OSError, match="Cairnwork could not run git: GIT_COMMAND_FAILED: boom"):
            store.import_bundle(project, bundle, used_dir(store))


def test_a_failed_bundle_create_is_classified_by_its_cause(store, project, tmp_path, monkeypatch):  # noqa: F811
    _base, _sha, bundle = supplied(project, tmp_path)
    real = ds.run_git
    cause: list[BaseException] = []
    seen: list[Any] = []

    def run(repo, *args, **kwargs):
        if args[:2] == ("bundle", "create"):
            exc = GitCommandError("boom")
            exc.__cause__ = cause[0]
            raise exc
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(ds, "run_git", run)
    monkeypatch.setattr(ds, "storage_exhausted", lambda *d: seen.append(d) or False)
    cause.append(subprocess.CalledProcessError(1, "git"))
    with pytest.raises(OSError, match="Cairnwork could not run git: GIT_COMMAND_FAILED: boom"):
        store.import_bundle(project, bundle, used_dir(store))
    assert seen and seen[0][-1] == store.path
    cause[0] = subprocess.TimeoutExpired("git", 1)
    err = refused(store, project, bundle)
    assert str(err) == "TEST_COMMIT_UNREADABLE: GIT_COMMAND_FAILED: boom"


def test_the_scratch_is_private_inside_the_store_without_templates_and_removed(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    _base, _sha, bundle = supplied(project, tmp_path)
    calls = spy_git(monkeypatch)
    store.import_bundle(project, bundle, used_dir(store))
    inits = [c for c in calls if c[1][:1] == ("init",)]
    assert inits
    args = inits[0][1]
    assert "--template=" in args and "--bare" in args
    assert inits[0][0].parent == store.path or Path(args[-1]).parent == store.path
    assert [p for p in store.path.iterdir() if p.suffix != ".bundle"] == []
    assert isinstance(store, DeferredStore)

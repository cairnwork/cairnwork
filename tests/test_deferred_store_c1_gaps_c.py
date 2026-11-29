"""C1 gaps in the deferred store, part 3: the base check, storage-failure arguments, the scratch."""

import tempfile
from pathlib import Path
from typing import Any

import pytest
from conftest import git
from test_deferred_store import make_bundle, used_dir
from test_deferred_store import store as store  # noqa: F401 - fixture
from test_deferred_store_c1_gaps import fail_git_on, held, spy_git
from test_deferred_tests import REGRESSION
from test_deferred_tests import project as project  # noqa: F401 - fixture

import cairnwork.deferred_store as ds
from cairnwork.deferred_tests import TestCommitRejected as Rejected

IDENT = ("-c", "user.email=t@e", "-c", "user.name=t")
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"


def spy_storage(monkeypatch, answer=False) -> list[tuple[Any, ...]]:
    seen: list[tuple[Any, ...]] = []
    monkeypatch.setattr(ds, "storage_exhausted", lambda *d: seen.append(d) or answer)
    return seen


def bundle_of(work, ref, tmp_path, name, *rest):
    out = tmp_path / f"{name}.bundle"
    git(work, "bundle", "create", str(out), ref, *rest)
    return out


def test_a_parent_that_is_not_in_the_mirror_is_refused_exactly(store, project, tmp_path):  # noqa: F811
    _base, _sha, _b = make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path)
    work = tmp_path / "author-supplied"
    full = bundle_of(work, "refs/heads/t", tmp_path, "full")  # carries its parent
    mirror = tmp_path / "mirror"
    git(tmp_path, "init", "-q", str(mirror))
    with pytest.raises(Rejected) as err:
        store.import_bundle(mirror, full, used_dir(store))
    assert err.value.code == "TEST_COMMIT_NOT_ON_BASE"
    assert str(err.value) == "TEST_COMMIT_NOT_ON_BASE: the parent is not in the mirror"


def test_a_root_commit_and_a_merge_are_not_a_single_parent_on_the_base(store, project, tmp_path):  # noqa: F811
    base, sha, _b = make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path)
    work = tmp_path / "author-supplied"
    root = git(work, *IDENT, "commit-tree", EMPTY_TREE, "-m", "r")
    git(work, "update-ref", "refs/heads/root", root)
    merge = git(work, *IDENT, "commit-tree", f"{sha}^{{tree}}", "-p", base, "-p", sha, "-m", "m")
    git(work, "update-ref", "refs/heads/merge", merge)
    for ref, name in (("refs/heads/root", "root"), ("refs/heads/merge", "merge")):
        extra = (f"^{base}",) if name == "merge" else ()
        bundle = bundle_of(work, ref, tmp_path, name, *extra)
        with pytest.raises(Rejected) as err:
            store.import_bundle(project, bundle, used_dir(store))
        assert err.value.code == "TEST_COMMIT_NOT_ON_BASE", name
        assert str(err.value) == "TEST_COMMIT_NOT_ON_BASE: its only parent must be the base", name


def test_every_store_side_git_failure_names_the_store_to_the_disk_check(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    sha = held(store, project, tmp_path)
    where = (Path(tempfile.gettempdir()), store.path)
    for word, call in (
        ("fetch", lambda: store.fetch_into(project, sha)),
        ("rev-list", lambda: store.parent(sha, project)),
        ("fetch", lambda: store.parent(sha, project)),
    ):
        seen = spy_storage(monkeypatch)
        fail_git_on(monkeypatch, word)
        with pytest.raises(OSError) as err:
            call()
        assert str(err.value) == "Cairnwork could not run git: GIT_COMMAND_FAILED: boom"
        assert seen == [where]
        monkeypatch.undo()


def test_import_failures_in_the_scratch_name_the_store_and_the_error(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    _base, _sha, bundle = make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path)
    where = (Path(tempfile.gettempdir()), store.path)
    for word in ("cat-file", "rev-list"):
        seen = spy_storage(monkeypatch, True)
        fail_git_on(monkeypatch, word)
        with pytest.raises(OSError) as err:
            store.import_bundle(project, bundle, used_dir(store))
        assert str(err.value) == "Cairnwork storage failure: GIT_COMMAND_FAILED: boom"
        assert seen == [where]
        monkeypatch.undo()


def test_a_failed_import_git_call_is_judged_with_the_store_as_owned_dir(
    store,
    project,
    tmp_path,
    monkeypatch,  # noqa: F811
):
    _base, _sha, bundle = make_bundle(project, {"tests/test_r.py": REGRESSION}, tmp_path)
    where = (Path(tempfile.gettempdir()), store.path)
    for word in ("list-heads", "create"):
        seen = spy_storage(monkeypatch, True)
        fail_git_on(monkeypatch, word)
        with pytest.raises(OSError) as err:
            store.import_bundle(project, bundle, used_dir(store))
        assert str(err.value) == "Cairnwork storage failure: GIT_COMMAND_FAILED: boom"
        assert seen == [where]
        monkeypatch.undo()


def test_a_repo_without_git_dir_is_judged_with_the_store(store, tmp_path, monkeypatch):  # noqa: F811
    nowhere = tmp_path / "nowhere"
    nowhere.mkdir()
    seen = spy_storage(monkeypatch, True)
    fail_git_on(monkeypatch, "--git-common-dir")
    with pytest.raises(OSError) as err:
        with ds._Scratch(store.path, nowhere):
            pass
    assert str(err.value) == "Cairnwork storage failure: GIT_COMMAND_FAILED: boom"
    assert seen == [(Path(tempfile.gettempdir()), store.path)]


@pytest.mark.parametrize("vanish", [False, True], ids=["real_scratch", "vanished_scratch"])
def test_a_failing_scratch_init_is_ours_and_leaves_nothing(store, project, monkeypatch, vanish):  # noqa: F811
    seen = spy_storage(monkeypatch)
    real = ds.run_git

    def run(repo, *args, **kwargs):
        if args[:1] == ("init",):
            real(repo, *args, **kwargs)  # a real, non-empty scratch: only the cleanup removes it
            if vanish:
                ds.shutil.rmtree(repo)  # a vanished scratch: the cleanup must not raise
            raise ds.GitCommandError("boom")
        return real(repo, *args, **kwargs)

    monkeypatch.setattr(ds, "run_git", run)
    with pytest.raises(OSError) as err:
        with ds._Scratch(store.path, project):
            pass
    assert str(err.value) == "Cairnwork could not run git: GIT_COMMAND_FAILED: boom"
    assert seen == [(Path(tempfile.gettempdir()), store.path)]
    assert list(store.path.iterdir()) == []


def test_the_scratch_is_a_bare_template_free_repository_inside_the_store(
    store, project, monkeypatch
):  # noqa: F811
    calls = spy_git(monkeypatch)
    made: list[tuple[Any, ...]] = []
    real = tempfile.mkdtemp

    def mkdtemp(*args: Any, **kwargs: Any):
        made.append((kwargs.get("dir"), kwargs.get("prefix")))
        return real(*args, **kwargs)

    monkeypatch.setattr(ds.tempfile, "mkdtemp", mkdtemp)
    scratch = ds._Scratch(store.path, project)
    with scratch as path:
        assert path.parent == store.path and scratch.dir == path
        alternates = (path / "objects" / "info" / "alternates").read_text()
        assert alternates.strip().endswith("/objects")
    assert made == [(store.path, ".scratch-")]
    assert [c[1] for c in calls if c[1][:1] == ("init",)] == [
        ("init", "--bare", "--quiet", "--template=")
    ]
    assert not path.exists()


def test_a_scratch_without_a_repo_borrows_nothing(store):  # noqa: F811
    scratch = ds._Scratch(store.path, None)
    assert scratch.dir == store.path
    with scratch as path:
        assert not (path / "objects" / "info" / "alternates").exists()


@pytest.mark.parametrize("vanish", [False, True], ids=["real_scratch", "vanished_scratch"])
def test_an_os_error_while_writing_the_alternates_removes_the_scratch(
    store, project, monkeypatch, vanish
):  # noqa: F811
    real = Path.write_text

    def write(self, *args, **kwargs):
        if self.name == "alternates":
            real(self, *args, **kwargs)  # the file is written, then the disk fails
            if vanish:
                ds.shutil.rmtree(self.parent.parent.parent)  # vanished: cleanup must not raise
            raise OSError("disk says no")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "write_text", write)
    with pytest.raises(OSError, match="disk says no"):
        with ds._Scratch(store.path, project):
            pass
    assert list(store.path.iterdir()) == []


def test_leaving_a_scratch_removes_it_with_its_contents_and_twice_is_quiet(store):  # noqa: F811
    scratch = ds._Scratch(store.path, None)
    with scratch as path:
        (path / "stray").write_text("x")
        assert list(store.path.iterdir()) == [path]
    assert list(store.path.iterdir()) == []
    scratch.__exit__(None, None, None)  # already gone: still quiet

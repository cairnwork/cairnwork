"""F09 parent-shim properties: bug-fix commits that earlier rounds marked UNPORTABLE.

Each property is written against entries the bug-fix commit's *parent* already had (check_roots_on_base,
test_paths, hidden_tests, DeferredStore.import_bundle) and is RED on C^ by assertion, green on main.
The one adaptation is a signature shim: hidden_tests gained a ``local`` argument in 18db7758d2.

  8c355aec9a  case-variant parent of a symlinked test root is refused (found spelling is descended)
  90fdb7df5a  a test path no verifier target can name, or over 512 UTF-8 bytes, is refused up front
  18db7758d2  an imported TestCase the test commit's tree can supply counts as a hidden test
  08bba8f10c  a linked worktree is a valid --repo-path for a bundle import

INEXPRESSIBLE (the fix creates the feature; the parent has no entry that could show the bug):
  1ac9a3f583 (deferred_collected is a new module run by the sandboxed verify path),
  ea44d98785 (data_exec_hook is a new runtime hook), 3ee00ff741 (deferred_store is a new module),
  60bca533e6 (a revert: the behaviour change is a deletion, so the only property is "absent").
"""

from __future__ import annotations

import ast
import inspect
import keyword
import os
import tempfile
from importlib import import_module
from pathlib import Path

import pytest
from cairnwork.deferred_store import DeferredStore
from cairnwork.deferred_tests import TestCommitRejected, check_roots_on_base
from cairnwork.deferred_tests import test_paths as paths_of_commit
from hypothesis import assume, given, settings
from hypothesis import strategies as st

from parent_shim_kit import commit, git, new_repo

PROP = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None
)
_WORD = st.from_regex(r"[a-z][a-z0-9_]{0,7}", fullmatch=True)
_FLIPS = st.lists(st.booleans(), min_size=3, max_size=5)


def _paths(repo: Path, base: str, test_commit: str) -> tuple[str, ...]:
    """test_paths' added paths; main returns (added, deleted), the parent only the added."""
    got = paths_of_commit(repo, base, test_commit)
    return got[0] if got and isinstance(got[0], tuple) else got


def _spell(name: str, flips: list[bool]) -> str:
    return "".join(
        c.upper() if flips[i % len(flips)] else c for i, c in enumerate(name)
    )


@PROP
@given(parent_flips=_FLIPS.filter(any), child_flips=_FLIPS, real_dir=st.booleans())
def test_8c355aec9a_case_variant_parent_symlinked_child_root(
    parent_flips: list[bool], child_flips: list[bool], real_dir: bool
) -> None:
    parent, child = _spell("pkg", parent_flips), _spell("tests", child_flips)
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        files = {"src/keep.py": "x = 1\n"}
        links = {}
        if real_dir:
            files[f"{parent}/{child}/test_a.py"] = "def test_a(): pass\n"
        else:
            links[f"{parent}/{child}"] = "../src"
        base = commit(repo, files, links)
        if real_dir:  # a real directory under a case variant is fine: nothing to refuse
            check_roots_on_base(repo, base, ("pkg/tests",))
            return
        with pytest.raises(TestCommitRejected) as caught:
            check_roots_on_base(repo, base, ("pkg/tests",))
        assert caught.value.code == "TEST_ROOT_NOT_A_DIRECTORY"


def _test_commit(repo: Path, base: str, files: dict[str, str]) -> str:
    git(repo, "checkout", "-q", "--detach", base)
    return commit(repo, files)


_BAD_CHAR = st.sampled_from([".", " ", "é"])


@PROP
@given(
    word=_WORD,
    tail=_WORD,
    bad=_BAD_CHAR,
    place=st.sampled_from(["stem", "dir"]),
)
def test_90fdb7df5a_python_test_path_no_target_can_name_is_refused(
    word: str, tail: str, bad: str, place: str
) -> None:
    odd = f"{word}{bad}{tail}"
    path = f"tests/test_{odd}.py" if place == "stem" else f"tests/{odd}/test_{word}.py"
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        base = commit(repo, {"README": "x\n"})
        test_commit = _test_commit(repo, base, {path: "def test_a(): pass\n"})
        with pytest.raises(TestCommitRejected) as caught:
            paths_of_commit(repo, base, test_commit)
        assert caught.value.code == "TEST_COMMIT_SCOPE"
        data = _test_commit(repo, base, {f"tests/data/{odd}.txt": "d\n"})
        assert _paths(repo, base, data) == (f"tests/data/{odd}.txt",)


@PROP
@given(size=st.integers(min_value=400, max_value=560))
def test_90fdb7df5a_path_over_core_text_limit_is_refused(size: int) -> None:
    head = (
        "tests/" + ("d" * 100 + "/") * 3
    )  # every part a target name: only the length counts
    path = head + "test_" + "x" * (size - len(head) - 8) + ".py"
    assert len(path.encode()) == size
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        base = commit(repo, {"README": "x\n"})
        test_commit = _test_commit(repo, base, {path: "def test_a(): pass\n"})
        if size <= 512:
            assert _paths(repo, base, test_commit) == (path,)
            return
        with pytest.raises(TestCommitRejected) as caught:
            paths_of_commit(repo, base, test_commit)
        assert caught.value.code == "TEST_COMMIT_SCOPE"


def _hidden(source: str, local: frozenset[str]) -> frozenset[str]:
    """hidden_tests of ``source``; the parent of 18db7758d2 takes the tree only."""
    tree = ast.parse(source)
    fn = import_module("cairnwork.deferred_nodes").hidden_tests
    return fn(tree, local) if "local" in inspect.signature(fn).parameters else fn(tree)


@PROP
@given(
    top=_WORD,
    sub=st.lists(_WORD, max_size=2),
    renamed=st.booleans(),
    relative=st.booleans(),
)
def test_18db7758d2_imported_testcase_the_tree_can_supply_is_hidden(
    top: str, sub: list[str], renamed: bool, relative: bool
) -> None:
    assume(not keyword.iskeyword(top) and not any(map(keyword.iskeyword, sub)))
    assume(top != "__future__")
    module = ".".join([top, *sub])
    name = "Base as TestCase" if renamed else "TestCase"
    prefix = "." if relative else ""
    source = f"from {prefix}{module} import {name}\n\n\nclass TestA({'TestCase'}):\n    pass\n"
    local = frozenset() if relative else frozenset({top})
    assert _hidden(source, local), "a TestCase the tree can supply may hold tests"
    if (
        not relative
    ):  # a framework's TestCase (top-level name absent from the tree) holds none
        assert not _hidden(source, frozenset({top + "x"}))


@PROP
@given(stem=_WORD, body=_WORD)
def test_08bba8f10c_bundle_import_from_a_linked_worktree(stem: str, body: str) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        project = new_repo(root / "project")
        base = commit(project, {"src/a.py": "x = 1\n"})
        work = root / "author"
        git(root, "clone", "-q", "--no-local", str(project), str(work))
        git(work, "checkout", "-q", "--detach", base)
        sha = commit(work, {f"tests/test_{stem}.py": f"def test_{body}(): pass\n"})
        git(work, "update-ref", "refs/heads/t", sha)
        bundle = root / "t.bundle"
        git(work, "bundle", "create", str(bundle), "refs/heads/t", f"^{base}")
        linked = root / "linked"
        git(project, "worktree", "add", "-q", "--detach", str(linked), base)
        store_dir = root / "state" / "deferred-tests"
        store_dir.mkdir(parents=True, mode=0o700)
        store = DeferredStore(store_dir)
        try:
            got = store.import_bundle(
                linked, bundle, root / "state" / "verify-used-tests"
            )
        except TestCommitRejected as exc:
            raise AssertionError(
                f"a linked worktree must import, got {exc.code}"
            ) from exc
        assert got == sha and store.has(sha)

"""Property: the hidden test commit cannot slip past the deferred-test gate.

Sources: d83d7addb2 (#925/#938, a changed test the AST reader cannot see), 07924502f3 (#488,
a case-only variant of a base path), bc7155cc84 (#843, entry-point metadata is not a test).
"""

from __future__ import annotations

import pytest
from conftest import commit_change, git
from hypothesis import assume, given
from hypothesis import strategies as st
from prop6_common import NAMES, PROP, scratch

import cairnwork.deferred_tests as dt

# one test the reader does not list, ``{v}`` its asserted value, ``{n}`` its name
HIDDEN = {
    "if_block": "if True:\n    def test_{n}():\n        assert {v}\n",
    "try_block": ("try:\n    def test_{n}():\n        assert {v}\nexcept Exception:\n    pass\n"),
    "nested_class": (
        "class TestOuter:\n    class TestInner:\n        def test_{n}(self):\n"
        "            assert {v}\n"
    ),
    "imported": "from helper{v} import test_{n}\n",
    "assigned": "test_{n} = make({v})\n",
    "walrus": "print(test_{n} := make({v}))\n",
    "loop_target": "for test_{n} in [make({v})]:\n    pass\n",
    "global_in_function": (
        "def _install():\n    global test_{n}\n    test_{n} = make({v})\n\n\n_install()\n"
    ),
}
KEEP = "def test_keep():\n    assert 1\n\n\n"


@pytest.mark.parametrize("form", sorted(HIDDEN))
@PROP
@given(name=NAMES)
def test_a_changed_test_the_reader_cannot_see_is_refused(form, name):
    with scratch() as repo:
        old, new = (HIDDEN[form].format(n=name, v=v) for v in (1, 0))
        base = commit_change(repo, {"tests/test_h.py": KEEP + old})
        commit = commit_change(repo, {"tests/test_h.py": KEEP + new})
        with pytest.raises(dt.TestCommitRejected) as got:
            dt.new_tests(repo, base, commit, ("tests/test_h.py",))
    assert got.value.code == "DEFERRED_TESTS_UNREADABLE"


@PROP
@given(name=NAMES)
def test_a_changed_class_decorator_changes_each_of_its_tests(name):
    body = f"class TestK:\n    def test_{name}(self):\n        assert 1\n"
    with scratch() as repo:
        base = commit_change(repo, {"tests/test_h.py": "@skip\n" + body})
        commit = commit_change(repo, {"tests/test_h.py": body})
        found = dt.new_tests(repo, base, commit, ("tests/test_h.py",))
    assert f"tests/test_h.py::TestK::test_{name}" in found


@PROP
@given(name=NAMES, part=st.sampled_from(["file", "directory"]))
def test_a_case_only_variant_of_a_base_path_is_refused_at_scope(name, part):
    old = f"tests/{name}/test_{name}.py"
    new = (
        f"tests/{name}/test_{name.upper()}.py"
        if part == "file"
        else f"tests/{name.upper()}/test_other.py"
    )
    with scratch() as repo:
        git(repo, "config", "core.ignorecase", "false")
        base = commit_change(repo, {old: "def test_a():\n    assert 1\n"})
        # built in the index only: a case-folding disk cannot hold both spellings
        blob = git(repo, "rev-parse", f"HEAD:{old}")
        git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{new}")
        tree = git(repo, "write-tree")
        commit = git(repo, "commit-tree", tree, "-p", base, "-m", "tests")
        with pytest.raises(dt.TestCommitRejected) as got:
            dt.test_paths(repo, base, commit)
    assert got.value.code == "TEST_COMMIT_SCOPE"


@PROP
@given(
    name=NAMES,
    kind=st.sampled_from([".dist-info", ".egg-info", ".DIST-INFO", ".Egg-Info"]),
    status=st.sampled_from(["A", "M", "D"]),
)
def test_entry_point_metadata_is_out_of_scope(name, kind, status):
    assume(not name.startswith("test"))
    assert dt.out_of_scope(f"tests/{name}{kind}/entry_points.txt", status)
    assert dt.out_of_scope(f"tests/{name}.egg-link", status)
    assert not dt.out_of_scope(f"tests/{name}/test_{name}.py", status)

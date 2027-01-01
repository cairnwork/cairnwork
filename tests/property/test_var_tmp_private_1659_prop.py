"""#1659 (#471 step 2b) as a property: /var/tmp is private to a bwrap run exactly as /tmp is.
Whatever the run's own roots under the two temporary trees are called, both trees are replaced
by an empty tmpfs that ends read-only, only the run's roots are put back (after the tmpfs), and
a root that is one of the trees, or a write root holding one, is refused. Policy text only, on
this host's real trees; nothing is mounted."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork_sandbox import bwrap
from cairnwork_sandbox.backend import SandboxError

TEMP = ("/tmp", "/var/tmp")
NAME = st.from_regex(r"[a-z][a-z0-9_]{0,10}", fullmatch=True)
# (which temporary tree, directory name, whether the run writes there)
ROOTS = st.lists(
    st.tuples(st.sampled_from(TEMP), NAME, st.booleans()),
    min_size=1,
    max_size=4,
    unique_by=lambda r: (r[0], r[1]),
)


def _lines(home: Path, reads=(), writes=(), owner=True) -> list[str]:
    policy = bwrap.BACKEND.policy(
        tuple(reads), tuple(writes), home=home, mask_home_credentials=owner
    )
    return policy.text.splitlines()


def _at(lines: list[str], *want: str) -> list[int]:
    return [i for i in range(len(lines)) if lines[i : i + len(want)] == list(want)]


@settings(deadline=None)
@given(roots=ROOTS, owner=st.booleans())
def test_each_temporary_tree_is_empty_read_only_and_holds_only_the_runs_roots(roots, owner):
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as in_tmp,
        tempfile.TemporaryDirectory(dir="/var/tmp") as in_var,
        tempfile.TemporaryDirectory() as home,
    ):
        bases = dict(zip(TEMP, (in_tmp, in_var), strict=True))
        reads, writes = [], []
        for tree, name, writable in roots:
            root = Path(os.path.realpath(bases[tree])) / name
            root.mkdir()
            (writes if writable else reads).append(root)
        other = Path(os.path.realpath(in_var)) / "Other"  # capital: never a generated name
        other.mkdir()
        lines = _lines(Path(home), reads, writes, owner)
        for tree in map(os.path.realpath, TEMP):
            (tmpfs,) = _at(lines, "--tmpfs", tree)
            (sealed,) = _at(lines, "--remount-ro", tree)
            for flag, group in (("--ro-bind", reads), ("--bind", writes)):
                for root in (str(r) for r in group if str(r).startswith(tree + "/")):
                    back = _at(lines, flag, root, root)
                    assert back and tmpfs < back[0] < sealed, (tree, flag, root, lines)
        assert not [line for line in lines if str(other) in line], lines
        # empty: nothing under (or holding) a tree is bound but the run's own roots
        mine = {str(r) for r in (*reads, *writes)}
        for i, flag in enumerate(lines[:-1]):
            if flag in ("--ro-bind", "--bind") and lines[i + 1] != "/":
                src = lines[i + 1]
                for tree in map(os.path.realpath, TEMP):
                    if src == tree or src.startswith(tree + "/") or tree.startswith(src + "/"):
                        assert src in mine, (src, lines)


@pytest.mark.parametrize("tree", TEMP)
@pytest.mark.parametrize("writable", [False, True])
def test_a_whole_temporary_tree_is_never_a_root(tree, writable):
    root = (Path(os.path.realpath(tree)),)
    with tempfile.TemporaryDirectory() as home, pytest.raises(SandboxError):
        _lines(Path(home), writes=root) if writable else _lines(Path(home), reads=root)


@pytest.mark.parametrize("tree", TEMP)
def test_a_write_root_holding_a_temporary_tree_is_refused(tree):
    """The holder (/, /var, or a home ancestor) is already refused as too broad, so this pins
    the outcome, not the private-tree loop in ``bwrap_private.private_flags``."""
    holder = Path(os.path.realpath(tree)).parent
    with tempfile.TemporaryDirectory() as home, pytest.raises(SandboxError):
        _lines(Path(home), writes=(holder,))

"""#1874 (Refs #1807): a run root below any registered verifier account's macOS base is a narrow
sweep root, so ``scope`` and ``entry_dirs`` accept it beside the intake's own run root, in any
letter case (APFS). Each base is named exactly, with no prefix rule: a shared directory whose name
merely starts like a base stays refused, and so does a base given as the root itself. The bases are
the directory names of ``VERIFIER_ACCOUNTS``, so a newly registered account fails here.

``scope`` only judges spellings: nothing is created, started or signalled. The platform flags and
the home directory are pinned, so Linux judges the same macOS paths."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from cairnwork import proc_cwd
from cairnwork.verifier_select import VERIFIER_ACCOUNTS

_HOME = "/Users/tester"
_INTAKE = f"{_HOME}/.local/share/cairnwork/state/runs"
_BASES = ("cairnwork", "cairnwork-v2")
_SEGMENT = st.from_regex(r"[a-z0-9]{1,8}", fullmatch=True)
_SPELL = st.sampled_from((str, str.upper, str.lower, str.swapcase))
_TAIL = st.one_of(
    st.sampled_from(("-worker", "-xa2", "-v", "-v22", "-v3", "-v2x", "x", "-v2-old")),
    st.from_regex(r"-?[a-z0-9]{1,5}", fullmatch=True),
)


@contextmanager
def _macos() -> Iterator[None]:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(proc_cwd, "_MACOS", True)
        patch.setattr(proc_cwd, "_DARWIN", True)
        patch.setattr(proc_cwd, "_home", lambda: _HOME)
        yield


def test_the_bases_are_those_of_the_registered_accounts():
    assert sorted(a.root.name for a in VERIFIER_ACCOUNTS.values()) == sorted(_BASES)


@given(
    base=st.sampled_from(_BASES),
    under=st.lists(_SEGMENT, min_size=1, max_size=3),
    attempt=_SEGMENT,
    spell=_SPELL,
)
@example(base="cairnwork-v2", under=["runs"], attempt="a1", spell=str)
@example(base="cairnwork", under=["runs"], attempt="a1", spell=str)
def test_a_run_root_below_any_account_base_is_accepted(base, under, attempt, spell):
    root = spell("/".join(("/Users/Shared", base, *under)))
    theirs, ours = f"{root}/{attempt}", f"{_INTAKE}/{attempt}"
    with _macos():
        assert proc_cwd.scope([theirs, ours], [_INTAKE, root]) == (theirs, ours)
        assert proc_cwd.entry_dirs(theirs, [_INTAKE, root]) == (theirs,)


@given(
    base=st.sampled_from(_BASES),
    tail=_TAIL,
    under=st.lists(_SEGMENT, min_size=1, max_size=3),
    attempt=_SEGMENT,
)
@example(base="cairnwork-v2", tail="x", under=["runs"], attempt="a1")
@example(base="cairnwork", tail="-v3", under=["runs"], attempt="a1")
def test_a_lookalike_or_a_bare_base_is_not_a_run_root(base, tail, under, attempt):
    assume(base + tail not in _BASES)
    lookalike = "/".join(("/Users/Shared", base + tail, *under))
    bare = f"/Users/Shared/{base}"
    with _macos():
        for root in (lookalike, bare, "/Users/Shared"):
            with pytest.raises(proc_cwd.OutOfScope, match="not a narrow run root"):
                proc_cwd.scope([f"{root}/{attempt}"], [_INTAKE, root])

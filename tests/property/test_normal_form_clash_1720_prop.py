"""#1720 (Refs #1477) as a property. A test commit is refused exactly when an added path, or one
of its directories, is a new spelling (case, or NFC/NFD form) of a name the resulting tree already
has or that another addition brings. Only strings are compared: git is stubbed."""

from __future__ import annotations

import itertools
import unicodedata
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import test_commit_paths

# one letter in its cases and in its composed (NFC) and decomposed (NFD) spellings, and a
# fullwidth "a", which is another name (NFKC is not applied)
UNITS = st.sampled_from(["a", "A", "\uff41", "e", "\u00e9", "e\u0301", "\u00c9", "E\u0301"])
SEGMENTS = st.lists(UNITS, min_size=1, max_size=2).map("".join)
PATHS = st.lists(SEGMENTS, min_size=1, max_size=3).map("/".join)


def _one(name: str) -> str:
    return unicodedata.normalize("NFD", unicodedata.normalize("NFD", name).casefold())


# the orders of four combining marks, U+0345 also written as the iota it folds to: some pairs are
# equal under a plain case fold but not after normalizing first
MARKS = ["\u0345", "\u0301", "\u0323", "\u0307"]
ORDERS = {"t_a" + "".join(order) + ".py" for order in itertools.permutations(MARKS)}
ORDERS |= {name.replace("\u0345", "\u03b9") for name in ORDERS}
FOLD_ONLY = [
    (one, two)
    for one, two in itertools.permutations(sorted(ORDERS), 2)
    if one.casefold() == two.casefold() and _one(one) != _one(two)
]


def _clash(base: list[str], added: list[str], deleted: list[str]) -> str | None:
    listing = "".join(name + "\0" for name in base)
    with mock.patch.object(test_commit_paths, "run_git", lambda *_a: listing):
        return test_commit_paths.case_variant_clash(Path("."), "base", added, deleted)


def _prefixes(path: str) -> list[str]:
    parts = path.split("/")
    return ["/".join(parts[:end]) for end in range(1, len(parts) + 1)]


def _refused(base: list[str], added: list[str], deleted: list[str]) -> bool:
    tree = {p for name in base if name not in deleted for p in _prefixes(name)}
    seen: set[str] = set()
    for path in added:
        for prefix in _prefixes(path):
            for held in (tree, seen):
                same = {q for q in held if _one(q) == _one(prefix)}
                if same and prefix not in same:
                    return True
            seen.add(prefix)
    return False


@given(
    st.lists(PATHS, max_size=4),
    st.lists(PATHS, min_size=1, max_size=3),
    st.lists(st.integers(0, 3), max_size=2),
)
@example(["tests/test_\u00e9.py"], ["tests/test_e\u0301.py"], [])  # the bug: NFD against NFC
@example(["tests/test_e\u0301.py"], ["tests/test_\u00e9.py"], [])  # and the other way
@example(["\u00e9/test_a.py"], ["e\u0301/test_b.py"], [])  # only the directories
@example([], ["test_\u00c9.py", "test_e\u0301.py"], [])  # two additions, through case and form
@example(["test_\u00e9.py"], ["test_e\u0301.py"], [0])  # the old spelling is deleted: allowed
@example(["a.py"], ["\uff41.py"], [])
def test_refused_exactly_when_an_addition_respells_a_name(base, added, picks):
    deleted = [base[i] for i in picks if i < len(base)]
    got = _clash(base, added, deleted)
    assert (got is not None) is _refused(base, added, deleted), (
        f"base {base!r} added {added!r} deleted {deleted!r}: {got!r}"
    )


@given(st.sampled_from(FOLD_ONLY))
def test_a_pair_that_plain_case_folding_equates_stays_refused(pair):
    """The normalized key is added to the case fold, never in its place."""
    old, new = pair
    assert _clash([old], [new], []) is not None, f"{old!r} then {new!r} passed"

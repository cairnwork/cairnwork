"""#1735 (Refs #1714) as a property. The collision groups of a tree are exactly the sets of
paths, and directories, that a filesystem folding case and Unicode form takes for one name:
every such spelling is in one group, and no other name is."""

from __future__ import annotations

import unicodedata

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import workspace

# one letter in its cases and in its composed (NFC) and decomposed (NFD) spellings
UNITS = st.sampled_from(["a", "A", "b", "e", "\u00e9", "e\u0301", "\u00c9", "E\u0301"])
SEGMENTS = st.lists(UNITS, min_size=1, max_size=2).map("".join)
NAMES = st.lists(st.lists(SEGMENTS, min_size=1, max_size=3).map("/".join), max_size=6)


def _expected(names: list[str]) -> list[list[str]]:
    same: dict[str, set[str]] = {}
    for name in names:
        parts = name.split("/")
        for end in range(1, len(parts) + 1):
            prefix = "/".join(parts[:end])
            one = unicodedata.normalize("NFD", prefix).casefold()
            same.setdefault(one, set()).add(prefix)
    return sorted(sorted(group) for group in same.values() if len(group) > 1)


@given(NAMES)
@example(["\u00e9.py", "e\u0301.py"])  # the bug: NFC and NFD spellings were not joined
@example(["\u00e9/x", "e\u0301/y"])  # only the directories collide
@example(["\u00c9", "e\u0301", "\u00e9"])  # one group through both case and form
@example(["a/b", "A/b"])
def test_every_spelling_of_one_name_is_in_one_group_and_nothing_else_is(names):
    got = workspace._case_collisions(names)
    assert got == _expected(names), f"{names!r}: {got!r}"

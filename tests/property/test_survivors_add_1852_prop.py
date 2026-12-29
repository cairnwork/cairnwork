"""#1852 (Refs #1851) as a property: adding survivor counts keeps at most MAX_LISTED argv rows,
and says ``listing=incomplete`` when the cut drops a row (never when every row is kept and neither
side said so). The count is the plain sum. Pure values, no process is read."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.survivor_argv import MAX_LISTED, Survivors

MARK = "listing=incomplete"
_ROWS = st.lists(st.sampled_from(["python", "git", "sh -c", "node"]), max_size=MAX_LISTED)
_REASONS = st.lists(st.sampled_from(["group kill refused", "group still running"]), max_size=2)
_PART = st.tuples(st.integers(0, 50), _ROWS, _REASONS)
_FULL = ["sh"] * MAX_LISTED


def _made(part) -> Survivors:
    count, rows, reasons = part
    return Survivors(count, tuple(rows), tuple(dict.fromkeys(reasons)))


@given(st.lists(_PART, min_size=2, max_size=4))
@example([(5, _FULL, []), (1, ["git"], [])])  # the bug: the sixth row vanished without a word
@example([(3, ["sh"] * 3, []), (3, ["git"] * 3, [])])
@example([(5, _FULL, []), (1, ["git"], []), (0, [], [])])  # the mark outlives a later merge
@example([(5, _FULL, []), (0, [], [])])  # exactly at the limit: nothing dropped, no mark
def test_a_sum_says_when_it_dropped_rows(parts):
    total, *rest = [_made(part) for part in parts]
    for one in rest:
        total = total + one
    rows = [row for part in parts for row in part[1]]
    reasons = list(dict.fromkeys(r for part in parts for r in part[2]))

    assert int(total) == sum(part[0] for part in parts)
    assert total.argv == tuple(rows[:MAX_LISTED])
    assert (MARK in total.reasons) == (len(rows) > MAX_LISTED), (len(rows), total.reasons)
    assert [r for r in total.reasons if r != MARK] == reasons
    assert len(total.reasons) == len(set(total.reasons)), total.reasons


@given(_PART, st.integers(0, 50))
@example((5, _FULL, []), 1)
def test_adding_a_plain_count_marks_nothing(part, more):
    before = _made(part)
    after = before + more
    assert (int(after), after.argv, after.reasons) == (part[0] + more, before.argv, before.reasons)

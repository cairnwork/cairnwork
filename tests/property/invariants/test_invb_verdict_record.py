"""INV-B14..B18: the parsed verifier record (verdict_record) is fail-closed, target ownership exact.

Implicit rules: (a) a candidate controls the report file, so ``well_formed`` must answer "malformed"
(None) and never raise, whatever JSON it holds; (b) ``Verdict.not_run`` is the gate for "did every
named target run": it lists a target exactly when no recorded test belongs to it, and a skipped
collector can never be hidden.
"""

from __future__ import annotations

import copy
import random

from _invb_common import pick
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.verdict_record import Verdict, well_formed

_TXT = st.text(alphabet="ab:.[]py_", max_size=6)
_ANY = st.recursive(
    st.one_of(st.none(), st.booleans(), st.integers(-3, 3), st.floats(allow_nan=False), _TXT),
    lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(_TXT, c, max_size=3)),
    max_leaves=6,
)
_KEYS = (
    "collect_errors collect_skipped renamed teardown_errors files fail_kind file_of "
    "exitstatus testsfailed"
).split()


@pick()
@given(
    st.dictionaries(st.sampled_from(_KEYS), _ANY, max_size=9),
    st.lists(_TXT, max_size=3),
    st.dictionaries(_TXT, _TXT, max_size=3),
)
def test_invb14_well_formed_never_raises_and_returns_consistent_shapes(data, collected, outcomes):
    got = well_formed(data, collected, outcomes, frozenset({"plugin:x"}))
    if got is None:
        return
    errors, skipped, renamed, teardown, files, kind, file_of, status = got
    for names in (errors, skipped, renamed, teardown, files):
        assert isinstance(names, list) and all(isinstance(n, str) for n in names)
    assert all(type(n) is int for n in status)
    assert all(n in outcomes for n in kind)
    if file_of is not None:
        assert len(file_of) == len(collected)
        assert all(type(n) is int and -1 <= n < len(files) for n in file_of)


_GOOD = {
    "collect_errors": [],
    "collect_skipped": ["a.py"],
    "renamed": [],
    "teardown_errors": [],
    "files": ["a.py", "b.py"],
    "fail_kind": {"t": "setup"},
    "file_of": [0, 1, -1],
    "exitstatus": 0,
    "testsfailed": 0,
}
_BAD_VALUES = [None, True, 1.0, "x", [None], [1], 7]


@pick()
@given(st.sampled_from(sorted(_GOOD)), st.sampled_from(_BAD_VALUES))
def test_invb15_a_malformed_field_makes_the_whole_record_malformed(key, bad):
    """One corrupt field (wrong type, bool for int, out-of-range index) refuses the record."""
    collected, outcomes = ["n1", "n2", "n3"], {"t": "passed"}
    assert well_formed(_GOOD, collected, outcomes, frozenset()) is not None
    data = copy.deepcopy(_GOOD)
    data[key] = bad
    if bad == _GOOD[key] or (key in ("exitstatus", "testsfailed") and type(bad) is int):
        return  # unchanged, or still a valid exact int
    if key == "file_of" and bad is None:
        return  # absent file_of is legal: no test owns a named target
    assert well_formed(data, collected, outcomes, frozenset()) is None


_FILE = st.sampled_from(["a.py", "b.py", "d/c.py"])
_FUNC = st.sampled_from(["test_x", "test_y", "TestK::test_z"])
_CASEID = st.sampled_from(["", "[1]", "[a-b]"])


@st.composite
def _verdicts(draw):
    nodes = draw(st.lists(st.tuples(_FILE, _FUNC, _CASEID), max_size=6, unique=True))
    outcomes = {f"{f}::{fn}{c}": "passed" for f, fn, c in nodes}
    paths = {f"{f}::{fn}{c}": f for f, fn, c in nodes}
    skipped = tuple(draw(st.lists(_FILE, max_size=2, unique=True)))
    return Verdict(ran=True, outcomes=outcomes, paths=paths, collect_skipped=skipped)


_TARGET = st.one_of(_FILE, st.tuples(_FILE, _FUNC).map(lambda t: f"{t[0]}::{t[1]}"))


def _oracle_owned(v: Verdict, target: str) -> bool:
    """Independent restatement: a recorded test of the target's own file whose id is the target,
    sits under it (``::``) or is one of its cases (``[``)."""
    file = target.split("::", 1)[0]
    return any(
        v.paths.get(n) == file and (n == target or n.startswith((target + "::", target + "[")))
        for n in v.outcomes
    )


@pick()
@given(_verdicts(), st.lists(_TARGET, max_size=4))
def test_invb16_not_run_lists_exactly_the_unowned_targets_then_skipped_collectors(v, targets):
    got = v.not_run(targets)
    missing = [t for t in targets if not _oracle_owned(v, t)]
    assert got == tuple(dict.fromkeys([*missing, *v.collect_skipped]))
    assert len(set(got)) == len(got)
    assert set(v.collect_skipped) <= set(got)  # a skipped collector is never hidden


@pick()
@given(_verdicts(), st.lists(_TARGET, max_size=4), st.integers(0, 2**16))
def test_invb17_not_run_is_order_insensitive_and_monotone_in_the_tests_that_ran(v, targets, seed):
    shuffled = list(targets)
    random.Random(seed).shuffle(shuffled)
    assert set(v.not_run(shuffled)) == set(v.not_run(targets))
    for node in list(v.outcomes)[:1]:  # dropping a recorded test can only add to what did not run
        fewer = Verdict(
            ran=True,
            outcomes={k: x for k, x in v.outcomes.items() if k != node},
            paths=v.paths,
            collect_skipped=v.collect_skipped,
        )
        assert set(v.not_run(targets)) <= set(fewer.not_run(targets))


@pick()
@given(_TARGET)
def test_invb18_a_test_recorded_under_another_file_never_owns_the_target(target):
    """paths[node] is the file pytest collected the item from; a node id that merely spells the
    target but was collected from another file does not count as having run it."""
    forged = Verdict(ran=True, outcomes={target: "passed"}, paths={target: "other_file.py"})
    assert target in forged.not_run([target])
    no_paths = Verdict(ran=True, outcomes={target: "passed"})
    assert target in no_paths.not_run([target])

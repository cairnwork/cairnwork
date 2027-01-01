"""#1736 (Refs #1700) as a property. When the classifier child is refused, the verdict says
whose fault it was: a memory gauge the host cannot read is UNCOMPARABLE and never
ANALYSIS_LIMIT; a child over its memory limit, or one that fails, still is ANALYSIS_LIMIT.
The child is a stand-in process and the gauge is injected."""

from __future__ import annotations

import sys
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import child_run, deferred_tests, p2p_collect

IDS = st.sets(st.sampled_from([f"tests/test_m.py::test_{n}" for n in "abc"]), max_size=3)
SLEEPS = "import time; time.sleep(60)"


def _refusal(code: str, reading: int | None, ids: set[str]) -> Exception:
    """How classification ends when the child runs ``code`` and the gauge reads ``reading``."""
    with (
        mock.patch.object(p2p_collect, "_classify_argv", lambda: [sys.executable, "-c", code]),
        mock.patch.object(child_run, "_group_rss_bytes", lambda *_args: reading),
    ):
        try:
            p2p_collect._run_classification(ids, set(), set(), {"base": {}, "test": {}})
        except (deferred_tests.BaseUncomparable, deferred_tests.TestCommitRejected) as exc:
            return exc
    raise AssertionError("the child gave no result, yet classification accepted it")


@given(IDS)
@example({"tests/test_m.py::test_a"})  # the bug: the host's failure was charged to the candidate
def test_an_unreadable_gauge_is_uncomparable_not_a_fault_of_the_candidate(ids):
    got = _refusal(SLEEPS, None, ids)
    assert isinstance(got, deferred_tests.BaseUncomparable), repr(got)
    assert got.comparison.kind == "UNCOMPARABLE"
    assert got.comparison.code == "P2P_CLASSIFY_ENV_UNUSABLE"


@given(IDS, st.integers(1, 2**40), st.integers(1, 120))
@example(set(), 1, 1)
def test_a_child_that_is_too_big_or_fails_is_still_an_analysis_limit(ids, over, status):
    cases = (
        (SLEEPS, p2p_collect.CLASSIFY_MEMORY_LIMIT + over),
        (f"raise SystemExit({status})", 0),
    )
    for code, reading in cases:
        got = _refusal(code, reading, ids)
        assert isinstance(got, deferred_tests.TestCommitRejected), f"{code}: {got!r}"
        assert got.code == "TEST_COMMIT_ANALYSIS_LIMIT", f"{code}: {got.code}"

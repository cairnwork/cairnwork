"""#1943: two refusals that every retry repeats carry one fixed sentence (by code alone)."""

import pytest

from cairnwork.deferred_overlay import FIXED_HINTS, TestCommitRejected, author_reason
from cairnwork.refusal_types import CandidateRejected

SYS = "CANDIDATE_SYS_PATH_MUTATION"
COLLECT = "DEFERRED_TESTS_COLLECT_FAILED"


@pytest.mark.parametrize("code", [SYS, COLLECT])
def test_both_codes_have_a_constant_hint(code):
    assert isinstance(FIXED_HINTS[code], str) and FIXED_HINTS[code]


@pytest.mark.parametrize("code", [SYS, COLLECT])
def test_the_hint_is_the_same_whatever_the_input(code):
    cls = CandidateRejected if code == SYS else TestCommitRejected
    one = author_reason(cls(code, "'a/one.py': CANARY1943 first"), True)
    two = author_reason(cls(code, "'zz/other.py': different text"), True)
    assert one.endswith("; " + FIXED_HINTS[code])
    assert two.endswith("; " + FIXED_HINTS[code])
    assert FIXED_HINTS[code] not in (one[: -len(FIXED_HINTS[code])], two)
    assert "CANARY1943" not in FIXED_HINTS[code]


def test_collect_failed_hint_does_not_say_rerun_the_task():
    assert "rerun the task" not in FIXED_HINTS[COLLECT]
    assert "will not change" in FIXED_HINTS[COLLECT]


def test_a_visible_run_is_unchanged():
    exc = CandidateRejected(SYS, "'a.py': x")
    assert author_reason(exc, False) == str(exc)

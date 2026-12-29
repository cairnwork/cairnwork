"""#2254 as a property: the failure reason says "no tests" only when the guard's record shows a
collection that finished and found none. A process that ends early leaves nothing recorded, and
exit 5 with an empty record then does not show that there were no tests. The rest of the label
("timeout", "collection error") and the reason it is put before stay as they are."""

from __future__ import annotations

from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.verdict_record import Verdict
from cairnwork.verifier_failure_summary import labelled_why

NODE = st.sampled_from(["tests/test_a.py::test_a", "tests/test_b.py::T::test_b[1]"])
OUTCOMES = st.dictionaries(NODE, st.sampled_from(["passed", "skipped", "failed"]), max_size=2)
COLLECTED = st.lists(NODE, max_size=2).map(tuple)
ERRORS = st.lists(st.sampled_from(["tests/test_c.py"]), max_size=1).map(tuple)
RETURNCODE = st.sampled_from([5, 5, 5, 0, 1, 2, -9, None])
BASE = st.sampled_from(["base", "base", "cand", "", None])
REASON = st.sampled_from(["", "pytest exited 5"])


@given(RETURNCODE, st.booleans(), ERRORS, OUTCOMES, COLLECTED, st.booleans(), BASE, st.booleans(),
       REASON)  # fmt: skip
@example(5, False, (), {}, (), False, "base", True, "pytest exited 5")  # ended early
def test_no_tests_is_said_only_after_a_finished_collection(
    returncode, timed_out, errors, outcomes, collected, finished, base, label, reason
):
    verdict = Verdict(
        False,
        outcomes,
        collect_errors=errors,
        collected=collected,
        collection_finished=finished,
    )
    batch = SimpleNamespace(
        ctx=SimpleNamespace(base_commit=base, test_commit=None),
        candidate_commit="cand",
        label_candidate=label,
    )

    got = labelled_why(batch, reason, SimpleNamespace(), verdict, None, returncode, timed_out)

    causes = []
    if label and base == "base" and "failed" not in outcomes.values():
        if timed_out:
            causes.append("timeout")
        if errors:
            causes.append("collection error")
        if returncode == 5 and finished and not outcomes and not collected:
            causes.append("no tests")
    said = [f"candidate run unusable ({', '.join(causes)})"] if causes else []
    assert got == "; ".join(said + ([reason] if reason else [])), (
        f"collection finished={finished}: the reason claims more than the record shows"
    )

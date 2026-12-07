"""inv2 (pb) CrossHair harnesses (asserts mode). Not collected by pytest. Run on M1:
  PYTHONPATH=src:tests/property crosshair check --analysis_kind=asserts --report_all \
    --report_verbose --per_condition_timeout 300 tests/property/crosshair_inv2_pb.py:<fn>
"""

from __future__ import annotations

from cairnwork import reasons, taskpaths


def h028_prefixes(path: str) -> None:
    assert len(path) <= 8  # precondition (leading assert)
    got = taskpaths._prefixes(path)
    parts = path.split("/")
    assert len(got) == len(parts)
    assert got[0] == parts[0] and got[-1] == path
    for i in range(len(got) - 1):
        assert got[i + 1] == got[i] + "/" + parts[i + 1]


def h043_all_skipped(collected: list[str], outcomes: dict[str, str]) -> None:
    assert len(collected) <= 3 and len(outcomes) <= 3  # precondition (leading asserts)
    if reasons.all_skipped(collected, outcomes):
        assert collected
        assert set(outcomes) == set(collected)
        assert all(v == "skipped" for v in outcomes.values())

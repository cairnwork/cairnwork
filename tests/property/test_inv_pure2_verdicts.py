# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-039 src/cairnwork/verdict_build.py:30-39; PUR-040 src/cairnwork/verdict_build.py:44-54; PUR-041 src/cairnwork/reasons.py:23-31; PUR-042 src/cairnwork/reasons.py:75-87; PUR-043 src/cairnwork/reasons.py:190-196; PUR-044 src/cairnwork/lineage.py:23-43; PUR-045 src/cairnwork/notary_schema.py:9,50-53
import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import lineage
from cairnwork.notary_schema import MIGRATIONS, SCHEMA_VERSION
from cairnwork.reasons import MAX_NAMES, _names, all_skipped, candidate_denial
from cairnwork.verdict_build import build_verdict


@given(st.one_of(st.none(), st.integers(), st.text(), st.lists(st.integers(), min_size=1)))
def test_pur_039_malformed_collected_shape_fails_closed(collected):
    """PUR-039: malformed collected shapes yield a non-ran empty verdict; verdict_build.py:30-39."""
    verdict = build_verdict({"collected": collected, "outcomes": {}, "skips": {}})
    assert verdict.ran is False and verdict.outcomes == {}


@given(
    st.lists(st.text(min_size=1), max_size=8),
    st.dictionaries(
        st.text(min_size=1), st.sampled_from(["passed", "failed", "skipped"]), max_size=8
    ),
)
def test_pur_040_ran_verdict_implies_complete_all_passed_nonempty_collection(collected, outcomes):
    """PUR-040: ran implies nonempty exact outcomes coverage and all passed; verdict_build.py:44-54."""
    verdict = build_verdict({"collected": collected, "outcomes": outcomes, "skips": {}})
    if verdict.ran:
        assert collected
        assert set(outcomes) == set(collected)
        assert all(value == "passed" for value in outcomes.values())


@given(st.lists(st.text(alphabet="abc[];:\n\t", max_size=180), max_size=12))
def test_pur_041_reason_names_are_bounded_and_clean(names):
    """PUR-041: reason output bounds count, name length and separators/hidden chars; reasons.py:23-31."""
    result = _names(names)
    shown = result.split(": ", 1)[1].split(", +", 1)[0]
    parts = shown.split(", ") if shown else []
    assert len(parts) <= MAX_NAMES
    assert all(len(item) <= 120 and all(ch.isprintable() for ch in item) for item in parts)
    assert all(not any(mark in item for mark in "[];:") for item in parts)


@given(
    st.sampled_from(
        [
            {},
            {"n": "failed"},
            {"n": "failed", "m": "passed"},
            {"n": "failed", "m": "skipped"},
            {"n": "passed"},
            {"n": "skipped"},
        ]
    ),
    st.booleans(),
    st.booleans(),
)
def test_pur_042_candidate_denial_requires_only_outside_root_eperm_failures(
    outcomes, missing_evidence, inside_root
):
    """PUR-042: every NON-passed test must be 'failed' with an outside-root EPERM path; passed tests are ignored; reasons.py:75-87.
    陳述修正：原測試把 passed 節點也算進「必須全 failed」；src 只檢查未通過者（failed = result != 'passed'）。"""
    path = "/private/allowed/file" if inside_root else "/private/outside/file"
    denied = {node: path for node in outcomes}
    nonpassed = [n for n, v in outcomes.items() if v != "passed"]
    if missing_evidence and nonpassed:
        denied.pop(nonpassed[0])
    result = candidate_denial(outcomes, denied, ["/private/allowed"])
    ok = (
        nonpassed
        and all(outcomes[n] == "failed" for n in nonpassed)
        and not missing_evidence
        and not inside_root
    )
    if ok:
        assert result == "/private/outside/file" and result.startswith("/")
    else:
        assert result == ""


@given(
    st.lists(st.text(min_size=1, max_size=12), max_size=6),
    st.dictionaries(
        st.text(min_size=1, max_size=12),
        st.sampled_from(["skipped", "passed", "failed"]),
        max_size=6,
    ),
)
def test_pur_043_all_skipped_requires_complete_nonempty_collection(collected, outcomes):
    """PUR-043: all_skipped true means nonempty collected and every exact outcome skipped; reasons.py:190-196."""
    if all_skipped(collected, outcomes):
        assert collected and set(outcomes) == set(collected)
        assert all(value == "skipped" for value in outcomes.values())


@given(
    url=st.sampled_from(
        [
            "https://user@github.com/org/repo",
            "https://github.com/org/repo/",
            "http://github.com/org/repo",
            "https://github.com.evil/org/repo",
        ]
    )
)
def test_pur_044_origin_grammar_rejects_noncanonical_urls(url, monkeypatch, tmp_path):
    """PUR-044: verify_origin requires exact canonical HTTPS GitHub repo URL; lineage.py:23-43."""
    monkeypatch.setattr(lineage, "run_git", lambda *_args: url)
    import pytest

    with pytest.raises(RuntimeError):
        lineage.verify_origin(tmp_path, "org/repo")


def test_pur_045_schema_migrations_cover_each_prior_version():
    """PUR-045: schema version is one beyond the contiguous migration keys; notary_schema.py:9,50-53."""
    assert SCHEMA_VERSION == max(MIGRATIONS) + 1
    assert set(MIGRATIONS) == set(range(1, SCHEMA_VERSION))

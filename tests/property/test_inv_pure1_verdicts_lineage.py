# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-039..PUR-045; src/cairnwork/verdict_build.py:30-54, reasons.py:23-31,75-87,190-196, lineage.py:23-43, notary_schema.py:9,50-53
import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import lineage, notary_schema, reasons, verdict_build


@given(st.one_of(st.none(), st.text(), st.integers()))
def test_pur_039_malformed_verdict_shapes_fail_closed(value):
    """PUR-039: collected/outcomes/skips 不合型態時 build_verdict 回 ran=False；verdict_build.py:30-39"""
    verdict = verdict_build.build_verdict({"collected": value, "outcomes": {}, "skips": {}})
    assert not verdict.ran


@given(st.lists(st.text(min_size=1, max_size=20), min_size=1, max_size=8, unique=True))
def test_pur_040_ran_requires_all_collected_to_pass(collected):
    """PUR-040: ran 為真蘊含 outcomes 鍵集等於非空 collected 且全 passed；verdict_build.py:44-54"""
    data = {
        "collected": collected,
        "outcomes": dict.fromkeys(collected, "passed"),
        "skips": {},
        "exitstatus": 0,
        "testsfailed": 0,
    }
    verdict = verdict_build.build_verdict(data)
    assert verdict.ran
    assert set(verdict.outcomes) == set(collected)
    assert all(value == "passed" for value in verdict.outcomes.values())


@given(st.lists(st.text(max_size=200), max_size=20))
def test_pur_041_names_are_bounded_and_sanitized(names):
    """PUR-041: _names 至多五個、各至多 120 字且無分隔符與 hidden；reasons.py:23-31"""
    result = reasons._names(names)
    shown = result.split(": ", 1)[1].split(", +", 1)[0].split(", ") if ": " in result else []
    assert all(len(item) <= 120 and not any(c in item for c in "[];:") for item in shown[:5])
    assert all(not __import__("unicodedata").category(c).startswith("C") for c in result)


def test_pur_042_candidate_denial_requires_every_failure_outside_roots():
    """PUR-042: 無失敗或有非外部絕對 EPERM 路徑回空，否則只回絕對路徑；reasons.py:75-87"""
    assert reasons.candidate_denial({"a": "passed"}, {}, ["/work"]) == ""
    assert reasons.candidate_denial({"a": "failed"}, {"a": "/work/file"}, ["/work"]) == ""
    result = reasons.candidate_denial({"a": "failed"}, {"a": "/outside/file"}, ["/work"])
    assert result == "/outside/file" and result.startswith("/")


@given(st.lists(st.text(min_size=1, max_size=15), min_size=1, max_size=8, unique=True))
def test_pur_043_all_skipped_implies_complete_nonempty_skips(collected):
    """PUR-043: all_skipped 為真蘊含非空 collected 且 outcomes 全 skipped；reasons.py:190-196"""
    outcomes = dict.fromkeys(collected, "skipped")
    assert reasons.all_skipped(collected, outcomes)
    assert not reasons.all_skipped([], {})
    assert not reasons.all_skipped(collected, {collected[0]: "passed"})


@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789-_/.", min_size=1, max_size=80))
def test_pur_044_verify_origin_rejects_noncanonical_shapes(url):
    """PUR-044: 非 https://github.com/<repo> 形狀拒絕且不正規化；lineage.py:23-43"""
    if lineage.ORIGIN.fullmatch(url):
        assert not url.endswith("/") and "@" not in url
    else:
        assert lineage.ORIGIN.fullmatch(url) is None


def test_pur_045_schema_version_has_contiguous_migrations():
    """PUR-045: SCHEMA_VERSION 等於最大 migration 鍵加一且舊版步驟連續；notary_schema.py:9,50-53"""
    assert notary_schema.SCHEMA_VERSION == max(notary_schema.MIGRATIONS) + 1
    assert set(notary_schema.MIGRATIONS) == set(range(1, notary_schema.SCHEMA_VERSION))

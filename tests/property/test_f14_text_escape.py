"""F14 — hidden characters never appear raw in refusal or finding text.

通用規則：候選輸入中的控制、格式與換行字元在拒絕訊息和 finding 中必須被跳脫，不能成為原始隱藏字元。
來源：9c2e8a32a2 PR #1831 / Issue #1813；6ef0828953 PR #1806 / Issue #1804；dcfd748310 PR #1543 / Issue #1516；da81542057 PR #1501 / Issue #1324；5183ce768f PR #1498 / Issues #1328、#1352、#1399；314519ffca PR #1343 / Issues #1257、#1268；1564f5d536 PR #1321 / Issue #1300；81d9f5286c PR #1259 / Issue #1217。
"""
# ruff: noqa: E501  (來源 commit 清單與長斷言說明)

from hypothesis import given
from hypothesis import strategies as st

from cairnwork.refusal_types import CandidateRejected, TaskRejected
from cairnwork.tamper_scan import Finding
from cairnwork.textclean import is_hidden, shown


@st.composite
def hidden_chars(draw):
    """Generate Unicode category C* and line or paragraph separators."""
    codepoint = draw(st.integers(min_value=0, max_value=0x10FFFF))
    char = chr(codepoint)
    if not is_hidden(char):
        # Keep generation bounded while exploring all Unicode scalar values.
        char = draw(
            st.sampled_from(
                ("\x00", "\x1b", "\u061c", "\u200e", "\u2028", "\u2029", "\u2066", "\ufeff")
            )
        )
    return char


@given(st.text(), hidden_chars(), st.text())
def test_shown_never_emits_hidden_input_raw(prefix, hidden, suffix):
    output = shown(prefix + hidden + suffix)
    assert hidden not in output
    assert all(not is_hidden(char) for char in output)


@given(st.text(), hidden_chars())
def test_typed_refusal_details_are_log_safe(prefix, hidden):
    detail = prefix + hidden
    for error in (TaskRejected("TASK", detail), CandidateRejected("CANDIDATE", detail)):
        assert hidden not in str(error)
        assert all(not is_hidden(char) for char in str(error))


@given(st.text(), hidden_chars(), st.integers(min_value=0, max_value=10000))
def test_finding_string_escapes_hidden_paths(path_prefix, hidden, line):
    finding = str(Finding(path_prefix + hidden, line, "rule"))
    assert hidden not in finding
    assert all(not is_hidden(char) for char in finding)

"""F14 — hidden characters never appear raw in refusal or finding text.

通用規則：候選輸入中的控制、格式與換行字元在拒絕訊息和 finding 中必須被跳脫，不能成為原始隱藏字元。
來源：9c2e8a32a2 PR #1831 / Issue #1813；6ef0828953 PR #1806 / Issue #1804；dcfd748310 PR #1543 / Issue #1516；da81542057 PR #1501 / Issue #1324；5183ce768f PR #1498 / Issues #1328、#1352、#1399；314519ffca PR #1343 / Issues #1257、#1268；1564f5d536 PR #1321 / Issue #1300；81d9f5286c PR #1259 / Issue #1217。
"""
# ruff: noqa: E501  (來源 commit 清單與長斷言說明)

import importlib
import os
import unicodedata
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped.

    Any other ImportError (a real import regression, even inside an existing module) propagates.
    Strict by default: an absent target fails, so CI cannot go green by skipping. Only
    PROP_PARENT_MODE=1 (the gate replaying an old parent commit) turns "absent" into a skip.
    Looked up inside each test, so a symbol missing on a parent only disables the tests using it.
    """
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")


# Independent oracle: listed by hand from the Unicode categories, not by cairnwork.textclean.
_LINE_BREAKS = frozenset("\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029")


PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def raw_hidden(char: str) -> bool:
    """A char a log reader could not see or that breaks a line: category C* or Zl or Zp."""
    return (
        unicodedata.category(char) in {"Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp"}
        or char in _LINE_BREAKS
    )


# Chars the cleaners legitimately rewrite even though a reader can see them: quotes and backslash
# (escaped), and the marker characters (broken up by log_safe).
_REWRITTEN = frozenset("\\'" + ":#[]")


def visible_kept(char: str) -> bool:
    """A char the output must keep verbatim: visible (not C*, Zl, Zp) and not rewritten on purpose."""
    return not raw_hidden(char) and char not in _REWRITTEN


def assert_visible_text_preserved(source: str, output: str) -> None:
    """Escaping must not erase content: every kept-visible char survives at least as often as in
    the input (escapes only add chars). Independent of cairnwork.textclean."""
    for char in {c for c in source if visible_kept(c)}:
        assert output.count(char) >= source.count(char), (char, source, output)


_CI_MARKERS = (
    "::error::",
    "::warning file=x::",
    "::set-output name=v::",
    "::add-mask::",
    "##[error]",
    "##[group]",
    "##[endgroup]",
)


@st.composite
def hidden_chars(draw):
    """Any Unicode scalar the independent oracle calls hidden, or one of the known sharp cases."""
    char = chr(draw(st.integers(min_value=0, max_value=0x10FFFF)))
    if not raw_hidden(char):
        char = draw(
            st.sampled_from(
                ("\x00", "\x1b", "\u061c", "\u200e", "\u2028", "\u2029", "\u2066", "\ufeff")
            )
        )
    return char


@st.composite
def ci_commands(draw):
    """A CI command marker: a known one, or any run of the marker characters ``: # [ ] ``."""
    known = st.sampled_from(_CI_MARKERS)
    free = st.text(alphabet=":#[]", min_size=2, max_size=6).filter(
        lambda t: "::" in t or "##[" in t
    )
    return draw(st.one_of(known, free))


@PROP_SETTINGS
@given(st.text(), hidden_chars(), st.text())
def test_shown_never_emits_hidden_input_raw(prefix, hidden, suffix):
    shown = _need("cairnwork.textclean", "shown")
    output = shown(prefix + hidden + suffix)
    assert_visible_text_preserved(prefix + hidden + suffix, output)
    assert hidden not in output
    assert not any(raw_hidden(char) for char in output)


@PROP_SETTINGS
@given(st.text(), hidden_chars())
def test_typed_refusal_details_are_log_safe(prefix, hidden):
    task_rejected = _need("cairnwork.refusal_types", "TaskRejected")
    candidate_rejected = _need("cairnwork.refusal_types", "CandidateRejected")
    detail = prefix + hidden
    for error in (task_rejected("TASK", detail), candidate_rejected("CANDIDATE", detail)):
        assert_visible_text_preserved(detail, str(error))
        assert hidden not in str(error)
        assert not any(raw_hidden(char) for char in str(error))


@PROP_SETTINGS
@given(st.text(), hidden_chars(), st.integers(min_value=0, max_value=10000))
def test_finding_string_escapes_hidden_paths(path_prefix, hidden, line):
    finding_cls = _need("cairnwork.tamper_scan", "Finding")
    finding = str(finding_cls(path_prefix + hidden, line, "rule"))
    assert_visible_text_preserved(path_prefix + hidden, finding)
    assert hidden not in finding
    assert not any(raw_hidden(char) for char in finding)


@PROP_SETTINGS
@given(st.text(alphabet=st.characters(blacklist_categories=("Cs",))), ci_commands(), st.text())
def test_log_safe_breaks_ci_command_markers_wherever_they_sit(prefix, marker, suffix):
    """``::`` and ``##[`` never survive in refusal text a CI log prints, at any position."""
    log_safe = _need("cairnwork.textclean", "log_safe")
    output = log_safe(prefix + marker + suffix)
    assert_visible_text_preserved(prefix + marker + suffix, output)
    assert "::" not in output
    assert "##[" not in output
    assert not any(raw_hidden(char) for char in output)


@PROP_SETTINGS
@given(ci_commands(), hidden_chars())
def test_a_hidden_char_cannot_smuggle_a_command_to_a_line_start(marker, hidden):
    """A newline-like char before a marker is escaped, so no output line starts a command."""
    log_safe = _need("cairnwork.textclean", "log_safe")
    output = log_safe(f"head{hidden}{marker}")
    assert_visible_text_preserved(f"head{hidden}{marker}", output)
    assert not any(raw_hidden(char) for char in output)
    assert not any(line.lstrip().startswith(("::", "##[")) for line in output.splitlines())

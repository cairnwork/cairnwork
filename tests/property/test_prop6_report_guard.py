"""Property: the report guard reads a value the test controls only after an exact-type check.

A hostile value never gets one of its own methods run as evidence: the record stays on the
fail-closed side. Source: 58d952b161 (#1368/#1373).
"""

from __future__ import annotations

import os
import types
from typing import Any

import pytest
from _pytest._code.code import ExceptionInfo
from _pytest.reports import TestReport
from hypothesis import given
from hypothesis import strategies as st
from prop6_common import NAMES, PROP

from cairnwork.report_denied import DENIED_SOURCE
from cairnwork.report_guard_parts import PARTS_SOURCE


def _plugin() -> dict:
    """The guard plugin's own source, executed as the verifier run executes it."""
    space = {name: __import__(name) for name in ("errno", "socket", "os", "sys", "pytest")}
    exec(DENIED_SOURCE + PARTS_SOURCE, space)
    return space


@PROP
@given(
    name=NAMES,
    reason=st.text(min_size=1, max_size=12).filter(str.isalnum),
    shape=st.sampled_from(["object", "true_int", "str_subclass"]),
)
def test_a_non_str_xfail_reason_does_not_hide_a_skip(name, reason, shape):
    class Truthy:
        def __bool__(self):
            return True

    class TextSub(str):
        pass

    value = {"object": Truthy(), "true_int": 1, "str_subclass": TextSub(reason)}[shape]
    node = f"t.py::{name}"
    shown = ("t.py", 1, f"Skipped: {reason}")
    report = TestReport(node, ("t.py", 0, name), {}, "skipped", shown, "call")
    report.wasxfail = value
    reporter = types.SimpleNamespace(_skips={}, _item_marks={})
    _plugin()["_record_skip"](reporter, report)
    assert reporter._skips == {node: {"kind": "runtime", "reason": reason}}


@PROP
@given(name=NAMES, field=st.sampled_from(["co_filename", "co_name"]))
def test_a_str_subclass_code_file_or_name_records_no_setup_denial(name, field):
    class Name(str):
        pass

    def raiser():
        raise PermissionError(1, "denied", "/x")

    top = os.path.realpath(os.getcwd())
    code = raiser.__code__.replace(co_filename=os.path.join(top, f"test_{name}.py"))
    renamed: Any = {field: Name(getattr(code, field))}
    code = code.replace(**renamed)
    with pytest.raises(PermissionError) as got:
        types.FunctionType(code, {})()
    info = ExceptionInfo.from_exception(got.value)
    assert _plugin()["_denied_origin"](info, top) is None  # doubt, never an attribution

"""tamper_scan resource caps, the widened pytest class list and the narrowed honest shapes.

Each test drives the public scan functions and asserts the finding rule (or its absence).
Sources: 6b0c5890 (#686), 9b5a7be5 (#690), 85014480 (#587), 09aa84e0 (#221).
"""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

from cairnwork.tamper_scan import added_lines, scan_added_lines

_NAME = st.from_regex(r"\Adep_[a-z]{1,8}\Z")


def _rules(path: str, rows: list[str], data: bytes | None = None, start: int = 1) -> set[str]:
    lines = list(enumerate(rows, start))
    extra: dict[str, Any] = {} if data is None else {"data": data}  # older trees take no bytes
    return {f.rule for f in scan_added_lines(path, lines, **extra)}


@pytest.mark.parametrize("module", ["sys", "os", "gc", "pytest"])
@settings(max_examples=4, deadline=None)
@given(count=st.integers(65, 140))
def test_a_file_binding_too_many_aliases_is_refused(count: int, module: str) -> None:
    rows = [f"import {module} as a{i}" for i in range(count)]
    assert "scan_budget" in _rules("lib.py", rows)


# no shrinking: one pass over this many rows takes minutes on an unbounded scan
@pytest.mark.parametrize("end", [b"\n", b"\r\n"], ids=["lf", "crlf"])
@settings(max_examples=1, deadline=None, phases=[Phase.generate])
@given(rows=st.integers(270_000, 320_000))
def test_a_file_of_many_empty_rows_is_refused(rows: int, end: bytes) -> None:
    data = end * rows + b"x = 1" + end
    assert "scan_budget" in _rules("lib.py", ["x = 1"], data, start=rows + 1)


@pytest.mark.parametrize(
    "shape", ["pytest.{c}.hook = f", "del pytest.{c}.hook", "setattr(pytest.{c}, 'h', f)"]
)
@pytest.mark.parametrize(
    "cls",
    ["Collector", "Class", "Module", "Package", "File", "Dir", "Directory", "DoctestItem",
     "FixtureDef", "TerminalReporter"],
)  # fmt: skip
def test_patching_a_collector_or_fixture_class_is_refused(cls: str, shape: str) -> None:
    assert "pytest_public_patch" in _rules("lib.py", [shape.format(c=cls)])


@pytest.mark.parametrize("indent", ["", "    ", "\t"], ids=["none", "spaces", "tab"])
@settings(max_examples=8, deadline=None)
@given(name=_NAME)
def test_a_comment_line_is_not_refused(name: str, indent: str) -> None:
    assert _rules("tests/test_x.py", [f"{indent}# {name}: never call os._exit(0) here"]) == set()


@pytest.mark.parametrize(
    "shape",
    [
        'sys.modules["{n}"] = MagicMock()',
        "del sys.modules['{n}']",
        'sys.modules.pop("{n}", None)',
        "sys.modules[__name__] = {n}",
    ],
)
@settings(max_examples=5, deadline=None)
@given(name=_NAME)
def test_a_literal_stub_of_an_unrelated_module_is_not_refused(name: str, shape: str) -> None:
    assert _rules("tests/test_x.py", [shape.format(n=name)]) == set()


@settings(max_examples=10, deadline=None)
@given(_NAME, _NAME)
def test_a_path_with_a_space_loses_gits_trailing_tab(folder: str, stem: str) -> None:
    path = f"{folder} x/{stem}.py"
    diff = f"--- /dev/null\n+++ b/{path}\t\n@@ -0,0 +1 @@\n+x = 1\n"
    assert list(added_lines(diff)) == [path]

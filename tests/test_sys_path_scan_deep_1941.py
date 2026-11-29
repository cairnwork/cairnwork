"""Issue #1941: the parameter walk must not recurse (synthetic deeply nested source).

A long ``+`` or attribute chain has no import-system signal, so the scan answers False
without raising, exactly as it did before the parameter exemption existed."""

from __future__ import annotations

import ast

import pytest

from cairnwork.sys_path_scan import may_edit_sys_path_blob, scan_sys_path_blob

HEAD = "import os\nimport stat\n"
CHAIN = " + ".join(["1"] * 6000)


def _quiet() -> dict[str, str]:
    return {
        "module chain 1500": HEAD + "x = " + " + ".join(["1"] * 1500) + "\n",
        "module chain 6000": HEAD + "x = " + CHAIN + "\n",
        "chain in a function": HEAD + "def f():\n    return " + CHAIN + "\n",
        "attribute chain 1500": HEAD + "x = a" + ".b" * 1500 + "\n",
        "string chain, module-named parameter": HEAD
        + "def f(stat):\n    return "
        + " + ".join(["'a'"] * 1500)
        + " + stat\n",
    }


@pytest.mark.parametrize("name", list(_quiet()))
def test_deep_source_without_a_signal_is_quiet(name: str) -> None:
    blob = _quiet()[name].encode()
    # Where the interpreter's own parser cannot read the source (a 6000-term chain raises
    # RecursionError in ast.parse on 3.11), the scan fails closed as it does on main; where it
    # can, the parameter walk must still answer False without raising.
    try:
        ast.parse(blob)
    except RecursionError:
        assert scan_sys_path_blob(blob) is None
        assert may_edit_sys_path_blob(blob) is True
        return
    assert scan_sys_path_blob(blob) is False
    assert may_edit_sys_path_blob(blob) is False


def test_deep_source_with_a_real_signal_is_still_flagged() -> None:
    blob = (HEAD + "import sys\nsys.path.insert(0, 'x')\nx = " + CHAIN + "\n").encode()
    assert scan_sys_path_blob(blob) is True
    assert may_edit_sys_path_blob(blob) is True

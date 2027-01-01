"""#1867 (#1807): the module part of a relative from-import names the package's own module, so it
is never compared with IMPORT_MODULES. The absolute form stays a signal, and a relative import
that takes a held name (sys, os, importlib, ...) stays one too."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.sys_path_names import HELD, HELD_IF_IMPORTED, IMPORT_MODULES
from cairnwork.sys_path_scan import _WORDS, scan_sys_path_blob

MODULES = st.sampled_from(sorted(IMPORT_MODULES))
# a source holding one of _WORDS anywhere is a signal by the byte search, before any import is read
UNWORDED = st.sampled_from(
    sorted(m for m in IMPORT_MODULES if not any(w in m.encode() for w in _WORDS))
)
LEVELS = st.integers(1, 4)
NAMES = st.from_regex(r"v_[a-z]{1,8}", fullmatch=True)
TAILS = st.lists(NAMES, max_size=2).map(lambda parts: "".join("." + p for p in parts))
HELD_NAMES = st.sampled_from(sorted(HELD | HELD_IF_IMPORTED))


def _signal(module: str, name: str) -> bool | None:
    source = f"from {module} import {name}\n\n\ndef f():\n    return {name}()\n"
    return scan_sys_path_blob(source.encode())


@given(UNWORDED, TAILS, LEVELS, NAMES)
@example("types", "", 1, "v_ok")  # the bug: ``from .types import ok`` was a signal
@example("site", "", 1, "v_ok")
@example("logging.config", "", 2, "v_ok")
def test_a_relative_module_named_like_machinery_is_no_signal(module, tail, level, name):
    relative = "." * level + module + tail
    got = _signal(relative, name)
    assert got is False, f"from {relative} import {name} read as a signal: {got}"


@given(MODULES, NAMES)
@example("types", "v_ok")
def test_the_absolute_import_of_machinery_stays_a_signal(module, name):
    assert _signal(module, name) is True, f"from {module} import {name} read as harmless"


@given(MODULES, LEVELS, HELD_NAMES)
@example("types", 1, "importlib")
@example("types", 1, "site")
def test_a_held_name_taken_by_a_relative_import_stays_a_signal(module, level, held):
    relative = "." * level + module
    assert _signal(relative, held) is True, f"from {relative} import {held} read as harmless"

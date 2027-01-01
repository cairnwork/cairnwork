"""#1854 (Refs #1809) as a property: a plugin the base run knows only by its dotted name is
refused for every changed or added file that the name can import (its bytecode, or a module below
it when it is a package), and the refusal, which carries candidate paths, is safe for a CI log.
No file is read: the record and the paths are values."""

from __future__ import annotations

import unicodedata
from dataclasses import replace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import assume, example, given
from hypothesis import strategies as st

from cairnwork import deferred_overlay
from cairnwork.collected_names import CollectedRecord
from cairnwork.runtime_reach import check_runtime_reach

_WORD = st.from_regex(r"[a-z][a-z0-9]{0,5}", fullmatch=True)
_NAME = st.lists(_WORD, min_size=1, max_size=3)
_LEAD = st.sampled_from(["", "src/", "lib/deep/"])
_SHAPES = ("source", "bytecode", "cached", "member")
_HOSTILE = st.sampled_from(
    ["::error::x", "##[group]", "a\n::b", "a\r##[b", "\x1b[31m", "\u202e", ":::", "\u2028::"]
)


def _refusal(name: str, changed, added, base) -> str | None:
    record = replace(CollectedRecord(frozenset(), ((name, None),), (), ()), root="/co")
    try:
        check_runtime_reach(record, changed, added, base)
    except deferred_overlay.TestCommitRejected as exc:
        return str(exc)
    return None


def _importable(shape: str, lead: str, parts: list[str], sub: str) -> tuple[str, tuple[str, ...]]:
    """(a file the name imports, what the base must hold for that)."""
    stem = lead + "/".join(parts)
    if shape == "source":
        return f"{stem}.py", ()
    if shape == "bytecode":
        return f"{stem}.pyc", ()
    if shape == "cached":
        head = lead + "".join(f"{p}/" for p in parts[:-1])
        return f"{head}__pycache__/{parts[-1]}.cpython-312.pyc", ()
    return f"{stem}/{sub}.py", (f"{stem}/__init__.py",)


@given(st.sampled_from(_SHAPES), _LEAD, _NAME, _WORD, st.booleans())
@example("bytecode", "src/", ["plug"], "m", False)  # the bug: only the .py spelling matched
@example("cached", "", ["pkg", "plug"], "m", False)
@example("member", "src/", ["plug"], "helper", False)  # a module of a package plugin
@example("member", "", ["plug"], "helper", True)
def test_every_file_the_plugin_name_imports_is_refused(shape, lead, parts, sub, is_added):
    path, package = _importable(shape, lead, parts, sub)
    changed, added = ((), (path,)) if is_added else ((path,), ())
    base = (*package, *changed)
    why = _refusal(".".join(parts), changed, added, base)
    assert why is not None and path in why, f"{'.'.join(parts)} imports {path}: {why}"


@given(_LEAD, _NAME, _WORD)
@example("src/", ["plug"], "helper")
def test_a_directory_that_is_no_package_of_that_name_is_not_refused(lead, parts, sub):
    assume(sub != parts[-1])  # a/b/b.py is itself importable as a.b
    stem = lead + "/".join(parts)
    other = f"{stem}_x"
    for path, base in ((f"{stem}/{sub}.py", ()), (f"{other}/{sub}.py", (f"{other}/__init__.py",))):
        why = _refusal(".".join(parts), (path,), (), (*base, path))
        assert why is None, f"{'.'.join(parts)} does not import {path}: {why}"


@given(_HOSTILE, _NAME)
@example("::error::x", ["plug"])  # the bug: the path reached the log as written
@example("a\n##[group]", ["plug"])
def test_the_refusal_is_safe_for_a_ci_log(hostile, parts):
    assume("/" not in hostile)
    path = f"{hostile}/{'/'.join(parts)}.py"
    why = _refusal(".".join(parts), (path,), (), (path,))
    assert why is not None, repr(path)
    assert "::" not in why and "##[" not in why, repr(why)
    assert not [c for c in why if unicodedata.category(c)[0] == "C"], repr(why)
    assert "\u2028" not in why, repr(why)

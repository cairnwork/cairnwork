"""What the test files of a tree read, when the gate's one reading per content does not show it.

``candidate_shadow`` parses each distinct content once, under one of its paths. A test file is read
for more names than another file, so the same bytes at a path that is no test file hid them; and a
test file that could not be read in full, or not at all, gave no names. The names found here are
kept apart from the others: the gate decides with and without them and refuses when either answer
does, so they can add a refusal but never grant an exemption."""

from __future__ import annotations

import ast
import re
import warnings
from collections.abc import Callable, Iterable, Mapping

UNREADABLE = (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError)

# A statement starts a line or follows ";" or ":". No pattern may retry a long text from many
# places: an open bracket therefore reads on to the end of the file instead of failing there.
_START = r"(?:^|[;:])[ \t\f]*"
_IMPORT = re.compile(_START + r"import[ \t]+([^\n#;]+)", re.MULTILINE)
_FROM = re.compile(
    _START + r"from(?=[ \t.])([\w. \t]*?)\bimport\b[ \t]*(\((?:[^)#]|#[^\n]*)*|[^\n#;]*)",
    re.MULTILINE,
)
_DOTTED = re.compile(r"""["']([^\W\d]\w*(?:\.[^\W\d]\w*)+)["']""")
_CALLED = re.compile(
    r"(?:import_module|__import__|importorskip)\s*\(\s*(?:\w+\s*=\s*)?\w?[\"']\.*(\w[\w.]*)"
)
_NAME = re.compile(r"[^\W\d]\w*")


def names_read_by_tests(
    sources: Iterable[tuple[str, str, str]],
    first_path: Mapping[str, str],
    source_bytes: Mapping[str, bytes],
    parsed: Mapping[str, set[str] | None],
    is_test_file: Callable[[str], bool],
    parse: Callable[[bytes, str], set[str]],
) -> set[str]:
    """Raw names of the test files in ``sources`` that were not read, or not as test files."""
    names: set[str] = set()
    for oid, path in {oid: path for _, path, oid in sources if is_test_file(path)}.items():
        if parsed[oid] is None or not is_test_file(first_path[oid]):
            names |= _read(source_bytes[oid], path, parse)
    return names


def _read(raw: bytes, path: str, parse: Callable[[bytes, str], set[str]]) -> set[str]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            ast.parse(raw, filename=path)
        except UNREADABLE:  # no source for this Python, maybe for the verifier's: read as text
            return _names_in_text(raw)
        try:
            return parse(raw, path)
        except UNREADABLE:  # it runs, but what it reads is not known: it may read anything
            return {"*"}


def _names_in_text(raw: bytes) -> set[str]:
    """The names in import lines and in quoted dotted names (``patch("pkg.mod.X")``). Not every
    word: that refused 42 of 1,535 honest changes in one project's history, this 1. A name the
    file puts together as it runs is not seen."""
    text = re.sub(r"\r\n?", "\n", raw.decode("utf-8", "replace")).replace("\\\n", " ")
    found = [part for pattern in (_IMPORT, _DOTTED, _CALLED) for part in pattern.findall(text)]
    found += [part for pair in _FROM.findall(text) for part in pair]
    return {name for part in found for name in _NAME.findall(part)} - {"as", "import"}

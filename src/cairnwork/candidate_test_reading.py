"""What the test files of a tree read, when the gate's one reading per content does not show it.

``candidate_shadow`` parses each distinct content once, under one of its paths. A test file is read
for more names than another file, so the same bytes at a path that is no test file hid them; and a
test file that could not be read in full gave no names at all. The names found here are kept apart
from the others: the gate decides with and without them and refuses when either answer does, so
they can add a refusal but never grant an exemption."""

from __future__ import annotations

import ast
import warnings
from collections.abc import Callable, Iterable, Mapping

UNREADABLE = (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError)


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
        except UNREADABLE:  # no source for this Python: gives no names, as before
            return set()
        try:
            return parse(raw, path)
        except UNREADABLE:  # it runs, but what it reads is not known: it may read anything
            return {"*"}

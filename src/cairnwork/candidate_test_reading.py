"""What the test files of a tree read, when the gate's one reading per content does not show it.

``candidate_shadow`` parses each distinct content once, under one of its paths. A test file is read
for more names than another file, so the same bytes at a path that is no test file hid them; and a
test file that could not be read in full, or not at all, gave no names. The names found here are
kept apart from the others: the gate decides with and without them and refuses when either answer
does, so they can add a refusal but never grant an exemption."""

from __future__ import annotations

import ast
import io
import re
import tokenize
import unicodedata
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping

UNREADABLE = (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError)

# A statement starts a line or follows ";" or ":". No pattern may retry a long text from many
# places: an open bracket therefore reads on to the end of the file instead of failing there.
_START = r"(?:^|[;:])[ \t]*"
_WORD = r"[\w\x80-\U0010ffff]"  # Python allows more characters in a name than \w
_IMPORT = re.compile(_START + r"import[ \t]+([^\n#;]+)", re.MULTILINE)
_FROM = re.compile(
    _START + rf"from(?=[ \t.])((?:{_WORD}|[. \t])*?)\bimport\b[ \t]*"
    r"(\((?:[^)#]++|#[^\n]*+)*+|[^\n#;]*)",
    re.MULTILINE,
)
_DOTTED = re.compile(rf"""["'](?!\d)({_WORD}+(?:\.{_WORD}+)+)["']""")
_ROUTE = re.compile(  # what can import a name that is written in any other way
    r"import_module|importlib|importorskip|__import__|\b(?:imp|pydoc|pkgutil|runpy|resolve|"
    r"code|codeop|exec|execfile|eval|compile|run_module|run_path|load_module)\b"
)
_NAME = re.compile(_WORD + "+")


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
    """The names in import statements and in quoted dotted names (``patch("pkg.mod.X")``), and every
    word of a file that has another way to import. Not every word of every file: that refused 42 of
    1,535 honest changes in one project's history, this 9. A name the file puts together as it
    runs is not seen."""
    text = "\n".join(_texts(raw))
    if _ROUTE.search(text):
        return set(_NAME.findall(text))
    found = [*_IMPORT.findall(text), *_DOTTED.findall(text)]
    found += [part for pair in _FROM.findall(text) for part in pair]
    return {name for part in found for name in _NAME.findall(part)} - {"as", "import"}


def _texts(raw: bytes) -> Iterator[str]:
    """``raw`` as UTF-8 and in the encoding it declares, each with and without joined lines: a
    backslash at the end of a comment joins nothing, and what is a comment is not known here."""
    try:
        declared = tokenize.detect_encoding(io.BytesIO(raw).readline)[0]
    except UNREADABLE:
        declared = "utf-8"
    for encoding in dict.fromkeys(("utf-8", declared)):
        try:
            text = raw.decode(encoding, "replace")
        except (LookupError, *UNREADABLE):  # not an encoding of text
            continue
        text = re.sub(r"\r\n?", "\n", unicodedata.normalize("NFKC", text))
        text = text.replace("\f", " ").replace("\ufeff", " ")
        yield text
        if "\\\n" in text:
            yield text.replace("\\\n", " ")

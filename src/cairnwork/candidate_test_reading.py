"""What the test files of a tree read, when the gate's one reading per content does not show it.

``candidate_shadow`` parses each distinct content once, under one of its paths. A test file is read
for more names than another file, so the same bytes at a path that is no test file hid them; and a
test file that could not be read in full, or not at all, gave no names. The names found here are
kept apart from the others: the gate decides with and without them and refuses when either answer
does, so they can add a refusal but never grant an exemption."""

from __future__ import annotations

import ast
import re
import unicodedata
import warnings
from collections.abc import Callable, Iterable, Iterator, Mapping
from itertools import islice

UNREADABLE = (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError)

# A statement starts a line or follows ";" or ":". No pattern may retry a long text from many
# places: an open bracket therefore reads on to the end of the file instead of failing there.
_START = r"(?:^|[;:])[ \t]*(?:lazy[ \t]+)?"  # "lazy": Python 3.15
_WORD = r"[\w\x80-\U0010ffff]"  # Python allows more characters in a name than \w
_IMPORT = re.compile(_START + r"import[ \t]+([^\n#;]+)", re.MULTILINE)
_FROM = re.compile(
    _START + rf"from(?=[ \t.])((?:{_WORD}|[. \t])*?)\bimport\b[ \t]*"
    r"(\((?:[^)#]++|#[^\n]*+)*+|[^\n#;]*)",
    re.MULTILINE,
)
_DOTTED = re.compile(rf"""["'](?!\d)({_WORD}+(?:\.{_WORD}+)+) *["']""")
# What can import a name that is written in any other way: parts of a word, whole words, and
# modules that count only when the file imports them (as plain words they are too common).
ROUTE_PARTS = ("import_module", "importlib", "importorskip", "__import__", "loadTestsFrom")
ROUTE_WORDS = (
    "imp pydoc pkgutil runpy resolve code codeop exec execfile eval compile run_module run_path "
    "load_module exec_module main modules dictConfig timeit cProfile profile pdb zipimport "
    "pickle _pickle"
).split()
ROUTE_MODULES = frozenset(
    "bdb trace doctest shelve marshal pkg_resources dill cloudpickle joblib".split()
)
_ROUTE = re.compile(rf"{'|'.join(ROUTE_PARTS)}|\b(?:{'|'.join(ROUTE_WORDS)})\b")
_CODING = re.compile(rb"[ \t\f]*#.*?coding[:=][ \t]*([-\w.]+)", re.DOTALL)
_LATIN_1 = re.compile(r"(?:latin|iso-8859|iso-latin)-1(?:-.*)?")  # as Python's tokenizer reads it
_LONGEST = 1024  # characters: no file has a longer name, and normalising takes quadratic time
_OPTION = re.compile(rf"""["']-[pm]({_WORD}+)""")  # pytest.main(["-pname"])
_ESCAPE = re.compile(r"\\(?:x[0-9a-fA-F]{2}|[0-7]{1,3}|[abfnrtv])")
# b"\x80\x02Nchelper\nattr\n.": the name ends its line, after the letter c, i or V and what stands
# before that (opcodes, a string). Each of the first four such letters counts as the opcode.
_LINE_END = re.compile(rf"((?:{_WORD}|\.)++)([\0\n]?)")
_OPCODE = re.compile("[ciV]")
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
    1,535 honest changes in one project's history, this 11. A name the file puts together as it
    runs is not seen."""
    text = "\n".join(_texts(raw))
    words = _words(text)
    found = [*_IMPORT.findall(text), *(part for pair in _FROM.findall(text) for part in pair)]
    imported = _words("\n".join(found))
    named = (imported | _words("\n".join(_DOTTED.findall(text)))) - {"as", "import"}
    if imported & ROUTE_MODULES or any(map(_ROUTE.search, words)):
        plain = _ESCAPE.sub("\0", text)
        ends = {word for word, end in _LINE_END.findall(plain) if end and len(word) <= _LONGEST}
        pickled = (e[m.end() :] for e in ends for m in islice(_OPCODE.finditer(e), 4))
        glued = [*_OPTION.findall(text), *pickled, plain]
        return named | words | _words("\n".join(glued))
    return named


def _words(text: str) -> set[str]:
    """The words of ``text`` as Python compares names (NFKC)."""
    short = {word for word in _NAME.findall(text) if len(word) <= _LONGEST}
    return {name for word in short for name in _NAME.findall(unicodedata.normalize("NFKC", word))}


def _texts(raw: bytes) -> Iterator[str]:
    """``raw`` as UTF-8 and in the encoding it declares, each with and without joined lines: a
    backslash at the end of a comment joins nothing, and what is a comment is not known here."""
    lines = re.split(rb"\r\n?|\n", raw, maxsplit=2)[:2]
    declared = [m[1].decode("ascii", "replace") for m in map(_CODING.match, lines) if m]
    latin_1 = [_LATIN_1.fullmatch(name.lower().replace("_", "-")) for name in declared]
    for encoding in dict.fromkeys(("utf-8", *declared, *["latin-1"][: any(latin_1)])):
        try:
            text = raw.decode(encoding, "replace")
        except (LookupError, *UNREADABLE):  # not an encoding of text
            continue
        text = re.sub(r"\r\n?", "\n", text).replace("\f", " ").replace("\ufeff", " ")
        yield text
        if "\\\n" in text:
            yield text.replace("\\\n", " ")

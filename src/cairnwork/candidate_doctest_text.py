"""Text doctests are judged by their content, not by whether pytest would collect them (#2044).

Every file of the commit tree that is not Python and holds ``>>>`` is read as text: decoded as
UTF-8 (a file that does not decode is skipped), ``\\r\\n`` and ``\\r`` turned into ``\\n``, and its
examples taken by ``doctest.DocTestParser`` (a parse error counts as a doctest signal). Each example
that compiles in ``single`` mode to an AST (nothing is run) is kept; the kept sources of one file
are joined, and the file is a signal when the joined text does not parse or
``writes_import_path`` finds an import-path write. The bare imports of the examples are returned per
file so the caller can refuse an added file named like an imported module.

Failure: a blob that cannot be read, or is over the read cap, raises ``GitCommandError``; the caller
counts that as a doctest launch. Capability ceiling: it is the scanner's own: code written to disk
at run time and imported later, and an example that edits library state without touching the path.
"""

from __future__ import annotations

import ast
import doctest
from collections.abc import Iterable, Mapping

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.test_commit_paths import _keys

_REGULAR = frozenset({"100644", "100755"})


def tree_entries(repo, commit: str) -> dict[str, tuple[str, str]]:
    """``path -> (mode, oid)`` of every entry of the commit tree."""
    raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
    entries: dict[str, tuple[str, str]] = {}
    for item in raw.split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            mode, _kind, oid = header.decode("ascii").split(" ")
            entries[path.decode("utf-8", "surrogateescape")] = (mode, oid)
    return entries


def regular_blobs(entries: Mapping[str, tuple[str, str]]) -> dict[str, str]:
    """``path -> oid`` of the plain files; symlinks and gitlinks are not blobs to read."""
    return {path: oid for path, (mode, oid) in entries.items() if mode in _REGULAR}


def read_blobs(repo, oids: Iterable[str]) -> dict[str, bytes]:
    """``oid -> bytes``; one blob over the read cap raises ``GitCommandError``."""
    blobs: dict[str, bytes] = {}
    for batch in _source_batches(repo, list(dict.fromkeys(oids))):
        blobs.update(_read_source_blobs(repo, batch))
    return blobs


def _bare_imports(node: ast.AST) -> set[str]:
    names: set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Import):
            names.update(alias.name.split(".", 1)[0] for alias in child.names)
        elif isinstance(child, ast.ImportFrom) and child.level == 0 and child.module:
            names.add(child.module.split(".", 1)[0])
    return names


def _examples(path: str, text: str) -> tuple[list[str], set[str]]:
    """The sources of the examples that compile, and the names they import."""
    sources: list[str] = []
    names: set[str] = set()
    for example in doctest.DocTestParser().get_examples(text):
        try:
            parsed = compile(example.source, path, "single", flags=ast.PyCF_ONLY_AST)
        except (SyntaxError, ValueError):
            continue  # pytest would fail this example, not run it
        sources.append(example.source)
        names |= _bare_imports(parsed)
    return sources, names


def text_doctests(files: Mapping[str, bytes]) -> tuple[bool, dict[str, set[str]]]:
    """``(signal, imports)`` for the non-Python files ``path -> bytes``: whether any example may
    write the import path or cannot be parsed, and the import keys of each file's examples."""
    imported: dict[str, set[str]] = {}
    for path in sorted(files):
        raw = files[path]
        if b">>>" not in raw:
            continue
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            continue
        text = text.replace("\r\n", "\n").replace("\r", "\n")
        try:
            sources, names = _examples(path, text)
        except ValueError:
            return True, {}  # the parser cannot read the examples: no judgement possible
        joined = "\n".join(sources)
        try:
            ast.parse(joined)
        except SyntaxError:
            return True, {}
        if writes_import_path(joined.encode("utf-8")):
            return True, {}
        imported[path] = {key for name in names for key in _keys(name)}
    return False, imported

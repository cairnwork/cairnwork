"""Text doctests are judged by their content, not by whether pytest would collect them (#2044).

Every file of the commit tree that is not Python and holds ``>>>`` is read as text. A symlink is
read too, as the bytes of the file it resolves to, under its own name (``link_files``): pytest
opens a path through its links and picks the doctest reader by the link's own name, so a rule that
skips links misses every link, whatever its suffix, chain length or target type. Decoded as
UTF-8 (a file that does not decode is skipped), ``\\r\\n`` and ``\\r`` turned into ``\\n``, and its
examples taken by ``doctest.DocTestParser`` (a parse error counts as a doctest signal). Each example
that compiles in ``single`` mode to an AST (nothing is run) is kept; the kept sources of one file
are joined, and the file is a signal when the joined text does not parse or
``writes_import_path`` finds an import-path write, or an example names a reflection builtin or
attribute (``DYNAMIC_NAMES`` / ``DYNAMIC_ATTRS``: ``getattr``, ``exec``, ``__dict__`` ...), which
builds at run time the words that scanner reads. The bare imports of the examples are returned per
file so the caller can refuse an added file named like an imported module.

Links (#2094 round 1): a link is followed one path component at a time, as the kernel does, up to
40 hops. One that ends at an in-tree directory adds nothing (its files are read under their own
paths); one that is absolute, leaves the tree, dangles, loops or ends at a gitlink raises
``ValueError`` and the caller counts it as a launch (false refusal: a repository with such a link),
except under a suffix-less name, which pytest's doctest collection never picks (the gate refuses
any config that changes the doctest globs or turns on doctest-modules, rule 2 of
candidate_doctest_signal): such a link is only recorded as unresolved, so a config that names it as
a module still refuses, and a collectable link that resolves through it still fails on its own walk.
main's ``candidate_stdlib_alias`` keeps judging every link on its own (#2113, layer1 decision: an
unrelated link never refuses). A link ending at a gitlink is refused under any name.

Failure: a blob that cannot be read, or is over the read cap, raises ``GitCommandError``; the caller
counts that as a doctest launch. Capability ceiling: it is the scanner's own: code written to disk
at run time and imported later, and an example that edits library state without touching the path.
"""

from __future__ import annotations

import ast
import doctest
import unicodedata
from collections.abc import Iterable, Mapping

from cairnwork.candidate_doctest_names import identifiers
from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.sys_path_names import DYNAMIC_ATTRS, DYNAMIC_NAMES
from cairnwork.test_commit_paths import _keys

_REGULAR = frozenset({"100644", "100755"})
_LINK = "120000"
_HOPS = 40
_REFLECTION = DYNAMIC_NAMES | DYNAMIC_ATTRS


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


_DIR = "\0dir:"


class _Unreadable(ValueError):
    """A link that does not resolve inside the tree (dangles, loops, absolute, leaves the tree, not
    text, case twin): refused under a doctest-collectable name, recorded as unresolved otherwise."""


def link_files(
    repo,
    entries: Mapping[str, tuple[str, str]],
    unresolved: set[str] | None = None,
    dir_links: dict[str, str] | None = None,
) -> dict[str, bytes]:
    """``link path -> bytes`` of the regular file each symlink of the tree resolves to; a link to an
    in-tree directory is left out. Raises ``ValueError`` for a link that does not resolve inside
    the tree (module docstring)."""
    links = {path: oid for path, (mode, oid) in entries.items() if mode == _LINK}
    if not links:
        return {}
    texts = read_blobs(repo, links.values())
    targets = {path: texts[oid] for path, oid in links.items()}
    dirs = {
        "/".join(parts[:end])
        for parts in (path.split("/") for path in entries)
        for end in range(1, len(parts))
    }
    folds: dict[tuple[str, str], int] = {}  # (directory, folded name) -> entries so named
    for name in dirs | set(entries):
        parent, _, leaf = name.rpartition("/")
        key = (parent, _fold(leaf))
        folds[key] = folds.get(key, 0) + 1
    found: dict[str, str] = {}
    for path in sorted(links):
        try:
            oid = _resolve(path, targets, entries, dirs, folds)
        except ValueError as error:
            if "." in path.rsplit("/", 1)[-1] or not isinstance(error, _Unreadable):
                raise  # a collectable name, or a gitlink end: fail closed
            if unresolved is not None:
                unresolved.add(path)
            continue  # no suffix: no text file name, and the target is not candidate content
        if oid is not None and oid.startswith(_DIR):
            if dir_links is not None:
                dir_links[path] = oid[len(_DIR) :]
        elif oid is not None:
            found[path] = oid
    blobs = read_blobs(repo, found.values())
    return {path: blobs[oid] for path, oid in found.items()}


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _resolve(
    path: str,
    targets: Mapping[str, bytes],
    entries: Mapping,
    dirs: set[str],
    folds: Mapping[tuple[str, str], int],
) -> str:
    """The blob oid ``path`` resolves to, ``_DIR`` + path for an in-tree directory; ValueError
    otherwise. Every link main's ``candidate_stdlib_alias`` resolver reports (absolute, leaving
    the tree, a target that is not text, a name with a case twin after a hop) raises
    ``_Unreadable``: refused under a collectable (suffixed) name, recorded otherwise."""
    pending, done, hops = path.split("/"), [], 0
    while pending:
        part = pending.pop(0)
        if part in ("", "."):
            continue
        if part == "..":
            if not done:
                raise _Unreadable(f"{path!r}: symlink leaves the tree")
            done.pop()
            continue
        if hops and folds.get(("/".join(done), _fold(part)), 0) > 1:
            raise _Unreadable(f"{path!r}: symlink names an entry that has a case twin")
        here = "/".join([*done, part])
        if here not in targets:
            done.append(part)
            continue
        hops += 1
        raw = targets[here]
        if not raw or b"\0" in raw:
            raise _Unreadable(f"{path!r}: symlink target is not text")  # main reports it too
        if raw.startswith(b"/"):
            raise _Unreadable(f"{path!r}: symlink is absolute")
        try:
            target = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise _Unreadable(f"{path!r}: symlink target is not text") from None
        if hops > _HOPS:
            raise _Unreadable(f"{path!r}: symlink loops")
        pending = target.split("/") + pending
    whole = "/".join(done)
    if any(entries.get("/".join(done[:i]), ("", ""))[0] == "160000" for i in range(1, len(done))):
        raise ValueError(f"{path!r}: symlink runs through a gitlink")  # fails closed, any name
    if not whole or whole in dirs:
        return _DIR + whole
    mode, oid = entries.get(whole, ("", ""))
    if mode == "160000":
        raise ValueError(f"{path!r}: symlink ends at a gitlink")  # fails closed, any name
    if mode not in _REGULAR:
        raise _Unreadable(f"{path!r}: symlink does not end at a file in the tree")
    return oid


def _reflects(node: ast.AST) -> bool:
    return any(ident in _REFLECTION for ident, _node, _field in identifiers(node))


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
        if _reflects(parsed):
            raise ValueError(f"{path!r}: a doctest example uses reflection")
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

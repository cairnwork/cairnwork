"""Stdlib-named names that reach a different file once the candidate changes a link (#2050).

Retargeting a directory link, adding a link inside a stdlib-named package, or turning a real
directory into a link changes the file a name reaches without editing that file, so the edited
paths cannot show it. When the candidate adds, changes or removes a link, both trees are resolved
the way the file system does (candidate_symlink_roots._real) and every name a link gives a file is
compared: a name with a standard-library-named module or package part that reaches another blob
in the candidate than in the base is returned as a view. The caller judges views only under a
launcher or a loose tree. Residual: a link with an absolute target, or one that leaves the
repository, reaches nothing here (the stdlib-named ones are judged by link_adds and link_views)."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable

from cairnwork.candidate_stdlib_links import _names
from cairnwork.candidate_symlink_roots import _read_targets, _real
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_LINK = "120000"
_BLOBS = frozenset({"100644", "100755", _LINK})
_MAX_LINKS = 4096  # more links than this in one tree: the caller fails closed under a launcher


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def alias_views(
    repo, candidate: str, entries: Iterable, own: set[str], names: frozenset[str]
) -> list[tuple[str, str]] | None:
    """(folded name, change type) for each stdlib-named name a tracked link gives a file whose
    blob differs between base and candidate; [] when the candidate changes no own link; None when
    a tree or a link cannot be read (the caller decides)."""
    entries = list(entries)
    if not any(e.path in own and _LINK in (e.before_mode, e.after_mode) for e in entries):
        return []
    try:
        after_files = _tree(repo, candidate)
        before_files = dict(after_files)
        for e in entries:
            before_files.pop(e.path, None)
            if e.before_oid and e.before_mode in _BLOBS:
                before_files[e.path] = (e.before_mode, e.before_oid)
        before = _reach(repo, before_files, names)
        after = _reach(repo, after_files, names)
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        return None
    out = []
    for name, (oid, alias) in sorted(after.items()):
        old = before.get(name)
        if alias and (old is None or old[0] != oid) and _named(name, after, names):
            out.append((name, "ADD" if old is None else "MODIFY"))
    return out


def _tree(repo, commit: str) -> dict[str, tuple[str, str]]:
    """Path -> (mode, blob id) for each file and link of ``commit``."""
    tree: dict[str, tuple[str, str]] = {}
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split(" ")
            if mode in _BLOBS:
                tree[path.decode("utf-8", "surrogateescape")] = (mode, oid)
    return tree


def _reach(repo, files: dict, names: frozenset[str]) -> dict[str, tuple[str, bool]]:
    """Folded name with a stdlib-named part -> (the blob it reaches, whether a link gives it),
    for each file's own path and each name a tracked link gives the file."""
    links = {_fold(p): oid for p, (mode, oid) in files.items() if mode == _LINK}
    if len(links) > _MAX_LINKS:
        raise ValueError("too many symlinks to resolve")
    texts = _read_targets(repo, set(links.values()))
    table = {link: [texts[oid]] for link, oid in links.items()}
    reals: dict[str, str | None] = {}
    for link in table:
        try:
            reals[link] = _real(link, table)
        except ValueError:
            reals[link] = None  # absolute or escaping: reaches no tracked file
    out: dict[str, tuple[str, bool]] = {}
    for path, (mode, oid) in files.items():
        if mode == _LINK:
            continue
        real = _fold(path)
        for name in _names(real, reals) if reals else {real}:
            if _part(name, names):
                out[name] = (oid, name != real)
    return out


def _part(name: str, names: frozenset[str]) -> bool:
    return any(p.split(".")[0] in names for p in name.split("/"))


def _named(name: str, reached: dict, names: frozenset[str]) -> bool:
    """A module named like a standard-library module, or a member of a stdlib-named package whose
    ``__init__`` marker the candidate holds (a namespace directory cannot shadow the module)."""
    parts = name.split("/")
    if parts[-1].split(".")[0] in names:
        return True
    for i, part in enumerate(parts[:-1]):
        here = "/".join(parts[: i + 1]) + "/__init__."
        if part.split(".")[0] in names and any(n.startswith(here) for n in reached):
            return True
    return False

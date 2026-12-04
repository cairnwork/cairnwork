"""Edited files reached through a tracked symlink whose link name is standard-library named (#2049).

A candidate that edits the target of a base symlink changes the module the link name imports, so
the edited path is judged under the link's name (the link stands for the file it reaches)."""

from __future__ import annotations

import posixpath
import unicodedata
from collections.abc import Iterable

from cairnwork.candidate_symlink_roots import _link_table
from cairnwork.gitcmd import GitCommandError


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def link_views(
    repo, candidate: str, entries: Iterable, own: set[str], names: frozenset[str]
) -> list[tuple[str, str]] | None:
    """(folded link path, change type) for each own added or modified file that a tracked symlink
    named like a standard-library module reaches; the link path takes the file's place. None when
    a stdlib-named link's target cannot be read (the caller decides, #2049)."""
    changes = [
        (_fold(e.path), e.change_type)
        for e in entries
        if e.path in own and e.change_type in ("ADD", "MODIFY")
    ]
    if not changes:
        return []
    out: list[tuple[str, str]] = []
    try:
        for link, targets in _link_table(repo, candidate, entries).items():
            if not any(part.split(".")[0] in names for part in link.split("/")):
                continue
            for raw in targets:
                target = raw.decode("utf-8")
                dest = _fold(posixpath.normpath(posixpath.join(posixpath.dirname(link), target)))
                for real, ctype in changes:
                    if real == dest or real.startswith(dest + "/"):
                        out.append((link + real[len(dest) :], ctype))
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        return None
    return out


def named_candidates(
    cands: list, tree: dict[str, str] | None, import_dir, names: frozenset[str]
) -> list[tuple[str, str, str]]:
    """The candidates named like a standard-library module, with their import directory."""
    out: list[tuple[str, str, str]] = []
    for path, ctype, direct in cands:
        directory = named_dir(path, tree if direct else None, import_dir, names)
        if directory is not None:
            out.append((path, ctype, directory))
    return out


def named_dir(path: str, tree, import_dir, names: frozenset[str]) -> str | None:
    """The directory a stdlib-named file is a top-level import in: its own name (#1829), or the
    directory above a stdlib-named package it lies in (#2049; no tree: every such package)."""
    found = import_dir(path)
    if found is not None:
        return found
    parts = path.split("/")[:-1]
    for i, part in enumerate(parts):
        marker = "/".join(parts[: i + 1]) + "/__init__.py"
        if part.casefold() in names and (tree is None or marker in tree):
            return "/".join(parts[:i])
    return None

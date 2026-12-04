"""Edited files reached through a tracked symlink whose link name is standard-library named (#2049).

A candidate that edits the target of a base symlink changes the module the link name imports, so
the edited path is judged under the link's name (the link stands for the file it reaches). Links
are followed the way the file system follows them (candidate_symlink_roots._real): chains, links
through directory links, links to the repository root, and escaping targets (#2050)."""

from __future__ import annotations

import posixpath
import unicodedata
from collections.abc import Iterable
from importlib.machinery import all_suffixes

from cairnwork.candidate_symlink_roots import _link_table, _real
from cairnwork.gitcmd import GitCommandError

_DEPTH = 8  # rounds of links stacked on one path
_MAX_NAMES = 256  # names one edited file may be reached by
_SUFFIXES = tuple(s.casefold() for s in all_suffixes())


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def is_module(path: str) -> bool:
    """A file that can be a module: a loadable suffix, or any file under ``__pycache__`` (#2050)."""
    leaf = path.rsplit("/", 1)[-1].casefold()
    return "/__pycache__/" in f"/{path.casefold()}/" or leaf.endswith(_SUFFIXES)


def _under(name: str, target: str) -> bool:
    return target == "" or name == target or name.startswith(target + "/")


def _step(frontier: set[str], reals: dict, found: set[str]) -> set[str]:
    """Names one more link deep: a link whose real directory or file holds a known name."""
    new: set[str] = set()
    for name in frontier:
        for link, target in reals.items():
            if target is None or not _under(name, target):
                continue
            if target == "" and name.startswith(link + "/"):
                continue  # a root link would repeat the same name forever
            alias = link + "/" + name if target == "" else link + name[len(target) :]
            if alias not in found:
                found.add(alias)
                new.add(alias)
    if len(found) > _MAX_NAMES:
        raise ValueError("too many names reach the edited file")
    return new


def _names(real: str, reals: dict) -> set[str]:
    """Every path that reaches the candidate's file ``real`` through tracked links."""
    found = {real}
    frontier = {real}
    for _ in range(_DEPTH):
        frontier = _step(frontier, reals, found)
        if not frontier:
            return found
    raise ValueError("links stack too deep")


def _one_hop(table: dict[str, list[bytes]]) -> dict[str, str | None]:
    """Link -> the path its own target text names (no further links followed); None when the
    target is absolute or leaves the repository."""
    hops: dict[str, str | None] = {}
    for link, targets in table.items():
        target = None
        if len(targets) == 1 and not targets[0].startswith(b"/"):
            joined = posixpath.normpath(
                posixpath.join(posixpath.dirname(link), _fold(targets[0].decode()))
            )
            target = None if joined.startswith("..") else ("" if joined == "." else joined)
        hops[link] = target
    return hops


def link_adds(entries: Iterable, own: set[str], names: frozenset[str]) -> bool:
    """Whether the candidate adds or retargets a symlink whose own name is a standard-library
    name (a directory link such as ``json`` has no module suffix, #2050)."""
    return any(
        e.path in own
        and e.change_type in ("ADD", "MODIFY")
        and e.after_mode == "120000"
        and e.path.rsplit("/", 1)[-1].casefold().split(".")[0] in names
        for e in entries
    )


def _stdlib_part(path: str, names: frozenset[str]) -> bool:
    return any(p.casefold().split(".")[0] in names for p in path.split("/"))


def _relevant(hops: dict[str, str | None], names: frozenset[str]) -> dict[str, str]:
    """Links whose resolution matters to a stdlib name: a link with a stdlib-named part in its own
    path, and each link that lies on the path (a prefix) of such a link's target, transitively.
    Link -> the stdlib-named link it serves (#2050)."""
    serves = {link: link for link in hops if _stdlib_part(link, names)}
    queue = list(serves)
    while queue:
        link = queue.pop()
        target = hops[link]
        if target is None:
            continue
        for other in hops:
            if other not in serves and (target == other or target.startswith(other + "/")):
                serves[other] = serves[link]
                queue.append(other)
    return serves


def _swapped(
    changes: list[tuple[str, str, bool]], entries: list, hops: dict, serves: dict, names
) -> list[tuple[str, str]]:
    """Views for a link the candidate adds or retargets that lies on a stdlib name's path: the
    stdlib-named link whose target it is on the way to, or a stdlib-named file deleted below it
    (a real directory turned into a link, #2050)."""
    out: list[tuple[str, str]] = []
    for path, ctype, is_link in changes:
        if not is_link:
            continue
        for link, serving in serves.items():
            target = hops[link]
            if target is not None and (target == path or target.startswith(path + "/")):
                out += [(serving, ctype), (serving + "/__init__.py", ctype)]
        out += [
            (_fold(e.path), ctype)
            for e in entries
            if e.change_type == "DELETE"
            and _fold(e.path).startswith(path + "/")
            and _stdlib_part(_fold(e.path), names)
        ]
    return out


def link_views(
    repo, candidate: str, entries: Iterable, own: set[str], names: frozenset[str]
) -> list[tuple[str, str]] | None:
    """(folded path, change type) for each own added or modified file, under each name a tracked
    symlink gives it that has a standard-library-named part. None when a link that matters to a
    stdlib name cannot be resolved (the caller decides, #2049, #2050)."""
    entries = list(entries)
    changes = [
        (_fold(e.path), e.change_type, e.after_mode == "120000")
        for e in entries
        if e.path in own and e.change_type in ("ADD", "MODIFY")
    ]
    if not changes:
        return []
    out: list[tuple[str, str]] = []
    try:
        table = _link_table(repo, candidate, entries)
        hops = _one_hop(table)
        serves = _relevant(hops, names)
        reals: dict[str, str | None] = {}
        for link in table:
            try:
                reals[link] = _real(link, table)
            except ValueError:
                if link in serves:  # only a link that matters to a stdlib name fails closed
                    raise
                reals[link] = None
        for real, ctype, is_link in changes:
            # a link the candidate adds or retargets is also reached by the links that name it
            found = _names(real, reals) | (_names(real, hops) if is_link else set())
            for name in found:
                if name != real and _stdlib_part(name, names):
                    out.append((name, ctype))
        out += _swapped(changes, entries, hops, serves, names)
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        return None
    return out


def named_candidates(
    cands: list, tree: dict[str, str] | None, import_dir, names: frozenset[str], broad: bool = False
) -> list[tuple[str, str, str, bool]]:
    """The candidates named like a standard-library module: (path, change, import directory,
    indirect). Indirect: a link view, or a file under a stdlib-named package (#2050)."""
    out: list[tuple[str, str, str, bool]] = []
    markers = None  # broad (launcher or loose): a package marker is any __init__.* entry (#2050)
    if broad and tree is not None:
        markers = {
            p.rpartition("/")[0]
            for p in tree
            if _fold(p.rsplit("/", 1)[-1]).startswith("__init__.")
        }
    for path, ctype, direct in cands:
        directory = named_dir(path, tree if direct else None, import_dir, names, markers)
        if directory is not None:
            out.append((path, ctype, directory, not direct or import_dir(path) is None))
    return out


def named_dir(path: str, tree, import_dir, names: frozenset[str], markers=None) -> str | None:
    """The directory a stdlib-named file is a top-level import in: its own name (#1829), or the
    directory above a stdlib-named package it lies in (#2049; no tree: every such package)."""
    found = import_dir(path)
    if found is not None:
        return found
    parts = path.split("/")[:-1]
    for i, part in enumerate(parts):
        here = "/".join(parts[: i + 1])
        known = tree is None or here + "/__init__.py" in tree or here in (markers or ())
        if part.casefold() in names and known:
            return "/".join(parts[:i])
    return None

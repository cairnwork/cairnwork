"""A standard-library-named module that a symlink makes the candidate's change reach (#2049).

``candidate_stdlib_root`` judges the paths a candidate adds or modifies. A symlink gives a file a
second name the change set never lists: the candidate edits ``pkg/impl.py`` and the base's
``pkg/json.py -> impl.py`` now loads other code, or it retargets ``pkg/app -> v1`` to ``v2`` and
``pkg/app/json.py`` is another file. One rule covers every such shape, with no list of shapes:

    Resolve both trees the way the file system does and walk them together by visible name. A
    visible module name that is standard-library-named (or lies in a package so named) and passes
    through a symlink in either tree must reach the same blob in both, or the change is reported.
    Code a name reached before and reaches no more (a deleted link, target or member) is a
    difference too. A directory only one tree reaches is walked on that side alone, so a whole
    sub-tree a change drops (or adds) is compared like any other.

"Before" is the candidate tree with the candidate's own entries put back, so only its own change
can differ. The walk keeps one state per pair of real directories, so a link to a parent directory
(``pkg/self -> .``) ends instead of unfolding without end.

A link is followed as far as any host would follow it, under both host semantics, and a change
either one reports is reported: a host that folds names (case, Unicode NFC/NFD, sharp s versus
"ss") reads a target name that matches one entry only by folding as that entry, a host that keeps
names exact reads it as no entry, so a change that reaches different code on the two is never
judged unchanged by picking one (#2096). A chain is followed up to the higher kernel limit (40);
beyond it no host resolves the chain, so it reaches no code, like a dangling link or a closed cycle. A link to
a submodule is a directory whose content this tree does not hold.

A link that cannot be followed is reported: always when its target is not text or names an entry
that has a case twin (hosts disagree on which one it is), and for an absolute target or one that
leaves the repository when its own name is standard-library-named or the candidate changed where
it stops or the path still to go. Each report carries ``where``: the real directory of the
candidate tree the name is an import in, so the caller can judge it there as it judges a direct
add; None when that is not known or the report is not about a module file or package marker. The
caller decides whether a report refuses. Not judged here: an unchanged link out of the repository
that comes back in by naming the checkout directory, an edit that reaches a package member through
no symlink, a submodule's content, a file the hidden tests add."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable
from typing import Any

from cairnwork.candidate_symlink_roots import _read_targets
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_LINK = "120000"
_FILES = ("100644", "100755")
_SUFFIXES = (".py", ".pyc", ".pyo", ".so", ".pyd")
_MAX_HOPS = 40  # the higher kernel limit (Linux); no host resolves a longer chain
_MAX_STATES = 100_000  # pairs of real directories the walk may visit
_NONE = ("none", "")
_OUTSIDE = "outside the repository"
UNREADABLE = "the candidate tree's symlinks cannot be read"
UNFOLLOWED = "a symlink that cannot be resolved inside the tree"
_CHANGED = (
    "{!r}: named like a standard-library module, and through a symlink it now loads a file the "
    "candidate changed or chose"
)
_REMOVED = (
    "{!r}: named like a standard-library module, and through a symlink it loaded code that the "
    "candidate removed"
)

_Hit = tuple[str, Any]  # "none" | "file" | "dir" | "bad", then the blob id, real path or why
_Found = tuple[str, str, str | None]  # visible path, reason, where (real import directory)
# before directory, after directory (None: absent on that side), inside a stdlib-named package,
# through a link, and the after directory the walk stepped from when the name is stdlib-named
_State = tuple[str | None, str | None, bool, bool, str | None]


class _Unresolved(Exception):
    """A link on the path is not followed; ``args`` are where, why, its target, the path left."""


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


class _Tree:
    """One tree by exact path: file blobs, link targets, and the names in each directory."""

    def __init__(
        self, entries: dict[str, tuple[str, str]], targets: dict[str, bytes], folding: bool = True
    ) -> None:
        self.folding = folding  # a host that folds names (APFS) or one that keeps them exact
        self.files: dict[str, str] = {}
        self.links: dict[str, bytes] = {}
        self.marks: dict[str, bool] = {}
        self.kids: dict[str, set[str]] = {"": set()}
        for path, (mode, oid) in entries.items():
            parts = path.split("/")
            for depth in range(len(parts)):
                self.kids.setdefault("/".join(parts[:depth]), set()).add(parts[depth])
            if mode == _LINK:
                self.links[path] = targets[oid]
            elif mode in _FILES:
                self.files[path] = oid
            else:  # a submodule: a directory whose content this tree does not hold
                self.kids.setdefault(path, set())
        self.folds: dict[str, dict[str, list[str]]] = {}
        for directory, kids in self.kids.items():
            for kid in sorted(kids):
                self.folds.setdefault(directory, {}).setdefault(_fold(kid), []).append(kid)

    def reach(self, start: str, name: str) -> tuple[_Hit, bool]:
        """What ``start/name`` is after every link is followed, and whether one was."""
        try:
            return self._follow(start.split("/") if start else [], [name])
        except _Unresolved as exc:
            return ("bad", exc.args), True

    def _follow(self, out: list[str], pending: list[str]) -> tuple[_Hit, bool]:
        hops = 0
        seen: set[tuple[str, tuple[str, ...]]] = set()
        while pending:
            seg = pending.pop()
            if seg in ("", "."):
                continue
            if seg == "..":
                if not out:
                    raise _Unresolved("", _OUTSIDE, b"", tuple(pending))
                out.pop()
                continue
            parent = "/".join(out)
            out.append(seg)
            path = "/".join(out)
            if hops and self.folding:  # a name a link target spells: a folding host may match it
                same = self.folds.get(parent, {}).get(_fold(seg), [])
                if len(same) > 1:
                    raise _Unresolved(path, "names differ only by case", b"", tuple(pending))
                if same and same[0] != seg:
                    out[-1] = same[0]
                    path = "/".join(out)
            if path in self.files:
                # a file followed by anything, even a bare "/" or "/.", is no path (ENOTDIR)
                return (_NONE if pending else ("file", self.files[path])), hops > 0
            if path in self.kids:
                continue
            if path not in self.links:
                return _NONE, hops > 0  # dangling
            hops += 1
            mark = (path, tuple(pending))
            if mark in seen:
                return _NONE, True  # a closed cycle names nothing
            seen.add(mark)
            target = self.links[path]
            out.pop()
            if target.startswith(b"/"):
                raise _Unresolved(path, _OUTSIDE, target, tuple(pending))
            try:
                if not target or b"\0" in target:
                    raise ValueError
                pending.extend(reversed(target.decode("utf-8").split("/")))
            except ValueError:  # also UnicodeDecodeError
                raise _Unresolved(path, "not text", target, tuple(pending)) from None
            if hops > _MAX_HOPS:
                return _NONE, True  # more links than any host follows
        return ("dir", "/".join(out)), hops > 0


def _entries(repo, commit: str) -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            mode, _, oid = header.decode("ascii").split(" ")
            out[path.decode("utf-8", "surrogateescape")] = (mode, oid)
    return out


def _marked(tree: _Tree, directory: str | None) -> bool:
    """Whether the directory holds a package marker (``__init__`` with a loadable suffix)."""
    if directory is None:
        return False
    if directory not in tree.marks:
        tree.marks[directory] = any(
            kid.split(".")[0] == "__init__" and kid.endswith(_SUFFIXES)
            for kid in tree.folds.get(directory, ())
        )
    return tree.marks[directory]


def _visit(
    before: _Tree, after: _Tree, names: frozenset[str], state: _State, name: str, visible: str
) -> tuple[_Found | None, _State | None]:
    """The report and the next directory state, if any, for one visible name of a state. A
    directory either tree reaches is walked, so a sub-tree only one side holds is compared too."""
    b_dir, a_dir, member, linked, up = state
    folded = _fold(name)
    stem = folded.split(".")[0]
    a_hit, a_link = after.reach(a_dir, name) if a_dir is not None else (_NONE, False)
    b_hit, b_link = before.reach(b_dir, name) if b_dir is not None else (_NONE, False)
    via = linked or a_link or b_link
    relevant = member or stem in names
    loadable = folded.endswith(_SUFFIXES)
    a_kind, b_kind = a_hit[0], b_hit[0]
    named = folded in names
    report: _Found | None = None
    if a_kind == "bad" or b_kind == "bad":
        side = a_hit if a_kind == "bad" else b_hit
        if relevant or (a_kind == "bad" and (b_hit != a_hit or side[1][1] != _OUTSIDE)):
            # judged where the link is: no host may load what it reaches from a root (#2093)
            report = (visible, f"{visible!r}: {UNFOLLOWED}", b_dir if a_dir is None else a_dir)
    if report is None and a_kind == "file":
        if via and relevant and loadable and b_hit != a_hit:
            where = a_dir if stem in names else up if stem == "__init__" else None
            report = (visible, _CHANGED.format(visible), where)
    elif report is None and b_kind == "file":  # reached a file, now none or a directory
        if via and relevant and loadable:
            report = (visible, _REMOVED.format(visible), None)
    elif report is None and a_kind != "dir" and b_kind == "dir":  # a package reached, now none
        if via and (member or (named and _marked(before, b_hit[1]))):
            report = (visible, _REMOVED.format(visible), None)
    if a_kind != "dir" and b_kind != "dir":
        return report, None
    a_next = a_hit[1] if a_kind == "dir" else None
    b_next = b_hit[1] if b_kind == "dir" else None
    marked = _marked(after, a_next) or _marked(before, b_next)
    return report, (b_next, a_next, member or (named and marked), via, a_dir if named else None)


def _walk(before: _Tree, after: _Tree, names: frozenset[str]) -> list[_Found]:
    found: list[_Found] = []
    start: _State = ("", "", False, False, None)
    seen: set[_State] = {start}
    todo: list[tuple[_State, str]] = [(start, "")]
    while todo:
        state, shown = todo.pop()
        kids: set[str] = set()
        if state[1] is not None:
            kids |= after.kids.get(state[1], set())
        if state[0] is not None:  # a name only the before tree holds is a name that vanished
            kids |= before.kids.get(state[0], set())
        for name in sorted(kids):
            visible = f"{shown}/{name}" if shown else name
            report, step = _visit(before, after, names, state, name, visible)
            if report is not None:
                found.append(report)
            if step is not None and step not in seen:
                if len(seen) >= _MAX_STATES:
                    raise ValueError("too many directories to walk")
                seen.add(step)
                todo.append((step, visible))
    return found


def stdlib_alias_changes(
    repo, candidate: str, entries: Iterable, own: set[str], names: frozenset[str]
) -> list[_Found]:
    """(visible path, reason, where): one per visible standard-library-named module that a symlink
    makes the candidate's own change reach or remove; empty when there is none. ``where`` is the
    real directory of the candidate tree the name is an import in, None when unknown or when the
    report is not about a module file or package marker. An unreadable tree is one report
    (``UNREADABLE``). ``names`` are the case-folded module names to protect."""
    try:
        after = _entries(repo, candidate)
        before = dict(after)
        for entry in entries:
            if entry.path not in own:
                continue
            if entry.before_oid and entry.before_mode:
                before[entry.path] = (entry.before_mode, entry.before_oid)
            else:
                before.pop(entry.path, None)
        links = {oid for mode, oid in (*after.values(), *before.values()) if mode == _LINK}
        if not links or before == after:
            return []
        targets = _read_targets(repo, links)
        found: list[_Found] = []
        for folding in (True, False):  # a change either host semantics reports is reported
            pair = (_Tree(before, targets, folding), _Tree(after, targets, folding))
            for item in _walk(*pair, names):
                if item not in found:
                    found.append(item)
        return found
    except (
        GitCommandError,
        OSError,
        ValueError,
        UnicodeError,
        MemoryError,
        RecursionError,
        LookupError,
    ):
        return [("", UNREADABLE, None)]

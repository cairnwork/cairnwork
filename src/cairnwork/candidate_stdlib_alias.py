"""A standard-library-named module that a symlink makes the candidate's change reach (#2049).

``candidate_stdlib_root`` judges the paths a candidate adds or modifies. A symlink gives a file a
second name the change set never lists: the candidate edits ``pkg/impl.py`` and the base's
``pkg/json.py -> impl.py`` now loads other code, or it retargets ``pkg/app -> v1`` to ``v2`` and
``pkg/app/json.py`` is another file. One rule covers every such shape, with no list of shapes:

    Resolve both trees the way the file system does and walk them together by visible name. A
    visible module name that is standard-library-named (or lies in a package so named) and passes
    through a symlink in either tree must reach the same blob in both, or the change is reported.

"Before" is the candidate tree with the candidate's own entries put back, so only its own change
can differ. The walk keeps one state per pair of real directories, so a link to a parent directory
(``pkg/self -> .``) ends instead of unfolding without end.

A link is followed as far as any host would follow it: a target name that matches one entry only
by case is that entry, and a chain is followed up to the higher kernel limit (40); beyond it no
host resolves the chain, so it reaches no code, like a dangling link or a closed cycle. A link to
a submodule is a directory whose content this tree does not hold.

A link that cannot be followed is reported: always when its target is not text or names an entry
that has a case twin (hosts disagree on which one it is), and for an absolute target or one that
leaves the repository when its own name is standard-library-named or the candidate changed where
it stops or the path still to go. The caller decides whether a report refuses. Not judged here:
an unchanged link out of the repository that comes back in by naming the checkout directory, an
edit that reaches a package member through no symlink, a submodule's content, a file the hidden
tests add."""

from __future__ import annotations

import unicodedata
from collections.abc import Iterable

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

# before directory (None: absent), after directory, inside a stdlib-named package, through a link
_State = tuple[str | None, str, bool, bool]


class _Unresolved(Exception):
    """A link on the path is not followed; ``args`` are where, why, its target, the path left."""


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


class _Tree:
    """One tree by exact path: file blobs, link targets, and the names in each directory."""

    def __init__(self, entries: dict[str, tuple[str, str]], targets: dict[str, bytes]) -> None:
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

    def reach(self, start: str, name: str) -> tuple[tuple, bool]:
        """What ``start/name`` is after every link is followed, and whether one was."""
        try:
            return self._follow(start.split("/") if start else [], [name])
        except _Unresolved as exc:
            return ("bad", exc.args), True

    def _follow(self, out: list[str], pending: list[str]) -> tuple[tuple, bool]:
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
            if hops:  # a name a link target spells: a host that folds case may meet another entry
                same = self.folds.get(parent, {}).get(_fold(seg), [])
                if len(same) > 1:
                    raise _Unresolved(path, "names differ only by case", b"", tuple(pending))
                if same and same[0] != seg:
                    out[-1] = same[0]
                    path = "/".join(out)
            if path in self.files:
                # a file followed by more segments is no path at all
                rest = any(s not in ("", ".") for s in pending)
                return (_NONE if rest else ("file", self.files[path])), hops > 0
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


def _walk(before: _Tree, after: _Tree, names: frozenset[str]) -> list[str]:
    found: list[str] = []
    start: _State = ("", "", False, False)
    seen = {start}
    todo = [(start, "")]
    while todo:
        (b_dir, a_dir, member, linked), shown = todo.pop()
        for name in sorted(after.kids.get(a_dir, ())):
            visible = f"{shown}/{name}" if shown else name
            folded = _fold(name)
            a_hit, a_link = after.reach(a_dir, name)
            b_hit, b_link = before.reach(b_dir, name) if b_dir is not None else (_NONE, False)
            via = linked or a_link or b_link
            relevant = member or folded.split(".")[0] in names
            if a_hit[0] == "bad":
                if relevant or b_hit != a_hit or a_hit[1][1] != _OUTSIDE:
                    found.append(f"{visible!r}: a symlink that cannot be resolved inside the tree")
            elif a_hit[0] == "file":
                if via and relevant and folded.endswith(_SUFFIXES) and b_hit != a_hit:
                    found.append(
                        f"{visible!r}: named like a standard-library module, and through a "
                        "symlink it now loads a file the candidate changed or chose"
                    )
            elif a_hit[0] == "dir":
                b_next = b_hit[1] if b_hit[0] == "dir" else None
                marked = _marked(after, a_hit[1]) or _marked(before, b_next)
                state: _State = (b_next, a_hit[1], member or (folded in names and marked), via)
                if state not in seen:
                    if len(seen) >= _MAX_STATES:
                        raise ValueError("too many directories to walk")
                    seen.add(state)
                    todo.append((state, visible))
    return found


def stdlib_alias_changes(
    repo, candidate: str, entries: Iterable, own: set[str], names: frozenset[str]
) -> list[str]:
    """Reasons, one per visible standard-library-named module that a symlink makes the candidate's
    own change reach; empty when there is none. An unreadable tree is one reason (``UNREADABLE``).
    ``names`` are the case-folded module names to protect."""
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
        return _walk(_Tree(before, targets), _Tree(after, targets), names)
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        return [UNREADABLE]

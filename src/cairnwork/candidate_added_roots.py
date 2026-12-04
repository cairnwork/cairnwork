"""Directories a tree may put on the import path, for the added-module shadow gate (#2045, D2).

A reader only. ``wide`` is set by any path write the reader cannot follow."""

from __future__ import annotations

import posixpath
import re
import shlex
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from cairnwork.candidate_pytest_shapes import selected_pytest_configs
from cairnwork.candidate_stdlib_root import _STARTUP, _fold, _tree_paths
from cairnwork.candidate_symlink_roots import with_symlink_aliases
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_TEST_LEAF = re.compile(r"(test_.*|.*_test|conftest)\.py")
_ARGFILE = re.compile(r"(?:^|[\s=:{'\"\[,])@([^\s'\"{}\],]+)")
_NOARG = frozenset("qvsxlhV")
_PATH_KEYS = frozenset({"pythonpath"})
_WIDE_OPTS = ("--config-file", "--rootdir", "--override-ini", "--doctest-modules", "--import-mode")
_TOX_FILES = ("tox.ini", "setup.cfg", "tox.toml", "pyproject.toml")
_TOX_KEYS = re.compile(r"set_?env|commands|legacy_tox_ini", re.I)
_OWN_RULES = re.compile(r"python_files|import[-_]mode", re.I)
_ERRORS = (GitCommandError, UnicodeError, ValueError, TypeError, AttributeError, KeyError)


@dataclass(frozen=True)
class ImportRoots:
    explicit: frozenset[str]  # repo-relative folded POSIX directories; "" is the repository root
    implicit: frozenset[str]  # "" plus the rootdir-insert directory of each test / conftest file
    wide: bool
    plugins: frozenset[str]  # top-level names given to ``-p`` in addopts / argfiles / tox
    reasons: tuple[str, ...]  # why ``wide`` is set (empty when it is not)
    order: tuple[str, ...]  # explicit roots in effective sys.path order, first occurrence kept


@dataclass
class _Acc:
    repo: Path
    tree: dict[str, str]
    commit: str
    roots: list[str] = field(default_factory=list)
    plugins: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)

    def widen(self, why: str) -> None:
        self.reasons.append(why)

    def text(self, path: str) -> str:
        return read_git_bytes(self.repo, "cat-file", "blob", f"{self.commit}:{path}").decode()


def import_roots(
    repo,
    commit: str,
    *,
    test_commit: str | None = None,
    import_paths: Iterable[str] = (),
) -> ImportRoots:
    """Import roots of ``commit`` (plus ``test_commit``'s configs and test / conftest sources).
    A candidate-content read error widens; a bad commit or repo raises ``GitCommandError`` and
    non-str ``import_paths`` ``TypeError``. ``import_paths`` are the verifier's own roots (outside
    the repository: left out), placed after the config roots."""
    accs = [_collect(repo, c) for c in (commit, test_commit) if c is not None]
    given = [r for r in map(_inside, import_paths) if r is not None]
    ordered = list(dict.fromkeys([*(r for acc in accs for r in acc.roots), *given]))
    reasons = [why for acc in accs for why in acc.reasons]
    explicit = frozenset(ordered)
    try:  # each tree resolves its own roots; the verifier's roots are those of ``commit``
        links = [(a.commit, a.roots) for a in accs] + [(commit, given)]
        explicit = frozenset().union(
            *(with_symlink_aliases(repo, c, frozenset(r)) for c, r in links)
        )
    except (UnicodeError, ValueError, GitCommandError):
        reasons.append("a symlink on a root cannot be resolved")
    return ImportRoots(
        explicit=explicit,
        implicit=frozenset({""}).union(*(_implicit(acc.tree) for acc in accs)),
        wide=bool(reasons),
        plugins=frozenset().union(*(acc.plugins for acc in accs)),
        reasons=tuple(dict.fromkeys(reasons)),
        order=tuple(dict.fromkeys([*ordered, *sorted(explicit - set(ordered))])),
    )


def _inside(path: str) -> str | None:
    path = posixpath.normpath(path.replace("\\", "/"))
    if path.startswith("/") or path == ".." or path.startswith("../"):
        return None
    return "" if path == "." else _fold(path)


def _collect(repo: Path, commit: str) -> _Acc:
    """Reads the pytest configs pytest really picks (shared helper); a root tox config widens."""
    acc = _Acc(repo, _tree_paths(repo, commit), commit)
    for path in acc.tree:
        if path.endswith(".pth") or path.rpartition("/")[2] in _STARTUP:
            acc.widen(f"startup file {path}")
    configs, reasons = selected_pytest_configs(repo, commit, acc.tree)
    acc.reasons += reasons
    for cfg in configs:
        try:
            if _OWN_RULES.search(acc.text(cfg.path)):
                acc.widen(f"config {cfg.path} picks test files or import mode by its own rule")
            _paths(acc, cfg.here, cfg.pythonpath)
            _opts(acc, cfg.here, cfg.addopts)
        except _ERRORS:
            acc.widen(f"config {cfg.path} cannot be read")
    try:  # read by the stacked tox step; until then any env or command widens
        for path in acc.tree:
            if _fold(path.rpartition("/")[2]) in _TOX_FILES and _TOX_KEYS.search(acc.text(path)):
                acc.widen(f"tox config {path} is not read yet")
    except _ERRORS:
        acc.widen("a tox config cannot be read")
    return acc


def _paths(acc: _Acc, here: str, parts: Iterable[str]) -> None:
    for part in parts:
        root = _inside(posixpath.join(here, part))
        if root is None:
            acc.widen(f"pythonpath {part!r} leaves the repository")
        else:
            acc.roots.append(root)


def _opts(acc: _Acc, here: str, items: Iterable[str]) -> None:
    for item in items:
        try:
            tokens = shlex.split(item)
        except ValueError:
            acc.widen("pytest options cannot be split")
            tokens = []
        for name in {*_ARGFILE.findall(item), *(t[1:] for t in tokens if t.startswith("@"))}:
            _argfile(acc, here, name)
        _tokens(acc, here, tokens)


def _argfile(acc: _Acc, here: str, name: str, depth: int = 0) -> None:
    """Any argument file in the tree widens (it is read on every run); its lines are followed, and
    the name is looked up without case, as macOS volumes do."""
    if depth > 8:
        return acc.widen("argument files nest too deep")
    names = {_fold(path): path for path in acc.tree}
    for cand in {posixpath.normpath(posixpath.join(here, name)), posixpath.normpath(name)}:
        if _inside(cand) is None:
            acc.widen(f"argument file {name!r} leaves the repository")
        path = names.get(_fold(cand))
        if path is not None and path not in acc.seen:
            acc.seen.add(path)
            acc.widen(f"argument file {path}")
            lines = [ln.strip() for ln in acc.text(path).splitlines() if ln.strip()]
            for line in lines:
                if line.startswith("@"):
                    _argfile(acc, here, line[1:], depth + 1)
            _tokens(acc, here, lines)


def _tokens(acc: _Acc, here: str, tokens: list[str]) -> None:
    for i, tok in enumerate(tokens):
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok.startswith("--"):
            name, eq, val = tok.partition("=")
            if name in _WIDE_OPTS:
                acc.widen(f"pytest option {name}")
                if name == "--override-ini":
                    _override(acc, here, val if eq else nxt)
            continue
        if not tok.startswith("-"):
            continue
        for j, flag in enumerate(tok[1:], 1):
            if flag in _NOARG:
                continue
            rest = tok[j + 1 :] or nxt
            if flag in "co":
                acc.widen(f"pytest option -{flag}")
                if flag == "o":
                    _override(acc, here, rest)
            elif flag == "p" and rest and not rest.startswith("no:"):
                acc.plugins.add(_fold(rest.split(".")[0]))
            break


def _override(acc: _Acc, here: str, value: str) -> None:
    key, _, paths = value.partition("=")
    if key.strip().casefold() in _PATH_KEYS:
        _paths(acc, here, paths.split())


def _implicit(tree: dict[str, str]) -> set[str]:
    found = set()
    for path in tree:
        if _TEST_LEAF.fullmatch(path.rsplit("/", 1)[-1]):
            parts = path.split("/")[:-1]
            while parts and "/".join([*parts, "__init__.py"]) in tree:
                parts.pop()
            found.add(_fold("/".join(parts)))
    return found

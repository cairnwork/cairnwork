"""Directories a tree may put on the import path, for the added-module shadow gate (#2045, D2).

Explicit roots come from structure only (pytest ``pythonpath``, tox / nox / Python ``PYTHONPATH``
writes, ``sys.path`` / ``addsitedir`` AST writers, argfile ``-o pythonpath``, symlinked roots).
``wide`` is set only by a path write the reader cannot follow; ``mock`` / ``environ`` /
``subprocess`` words never widen. Implicit roots are what pytest inserts for test files."""

from __future__ import annotations

import configparser
import posixpath
import re
import shlex
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field

from cairnwork.candidate_stdlib_root import _CONFIGS, _STARTUP, _fold, _tree_paths
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_TEST_LEAF = re.compile(r"(test_.*|.*_test|conftest)\.py")
_ARGFILE = re.compile(r"(?:^|[\s=:{'\"\[,])@([^\s'\"{}\],]+)")
_NOARG = frozenset("qvsxlhV")
_PATH_KEYS = frozenset({"pythonpath", "python_paths"})
_ERRORS = (GitCommandError, UnicodeError, ValueError, TypeError, AttributeError)
_PARSE = (
    configparser.Error,
    tomllib.TOMLDecodeError,
    SyntaxError,
    MemoryError,
    RecursionError,
)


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
    repo: object
    tree: dict[str, str]
    commit: str
    lanes: tuple[list[str], list[str], list[str]] = field(default_factory=lambda: ([], [], []))
    plugins: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)

    def widen(self, why: str) -> None:
        self.reasons.append(why)

    def root(self, lane: int, path: str) -> None:
        self.lanes[lane].append(path)


def import_roots(
    repo,
    commit: str,
    *,
    test_commit: str | None = None,
    import_paths: Iterable[str] = (),
) -> ImportRoots:
    """Import roots of ``commit``; with ``test_commit``, its configs and test / conftest sources
    are read too and the results are joined. ``import_paths`` are the verifier's own roots."""
    accs = [_collect(repo, commit, only_tests=False)]
    if test_commit is not None:
        accs.append(_collect(repo, test_commit, only_tests=True))
    for p in import_paths:
        accs[0].root(1, posixpath.normpath(p))
    ordered: list[str] = []
    for lane in range(3):
        for acc in accs:
            ordered.extend(_clean(r) for r in acc.lanes[lane])
    ordered = [r for r in dict.fromkeys(ordered) if r is not None]
    reasons = [why for acc in accs for why in acc.reasons]
    explicit = frozenset(ordered)
    implicit = frozenset({""}).union(*(_implicit(acc.tree) for acc in accs))
    return ImportRoots(
        explicit=explicit,
        implicit=implicit,
        wide=bool(reasons),
        plugins=frozenset().union(*(acc.plugins for acc in accs)),
        reasons=tuple(dict.fromkeys(reasons)),
        order=tuple(dict.fromkeys([*ordered, *sorted(explicit - set(ordered))])),
    )


def _clean(path: str) -> str | None:
    path = posixpath.normpath(path.replace("\\", "/")).rstrip("/")
    if path.startswith("/") or path == ".." or path.startswith("../"):
        return None
    return "" if path == "." else _fold(path)


def _collect(repo, commit: str, only_tests: bool) -> _Acc:
    acc = _Acc(repo, _tree_paths(repo, commit), commit)
    for path in sorted(acc.tree):
        leaf = path.rsplit("/", 1)[-1]
        if leaf.endswith(".pth") or leaf in _STARTUP:
            acc.widen(f"startup file {path}")
        elif leaf.casefold() in _CONFIGS or leaf.casefold() == "tox.toml":
            try:
                _config(acc, path, _blob(acc, path).decode("utf-8"))
            except (*_ERRORS, *_PARSE):
                acc.widen(f"config {path} cannot be read")
    return acc


def _blob(acc: _Acc, path: str) -> bytes:
    return read_git_bytes(acc.repo, "cat-file", "blob", f"{acc.commit}:{path}")


def _config(acc: _Acc, path: str, text: str) -> None:
    here = path.rpartition("/")[0]
    if path.casefold().endswith(".toml"):
        doc = tomllib.loads(text)
        tool = doc.get("tool", {})
        pytest_t = tool.get("pytest", {})
        for table in (doc.get("pytest", {}), pytest_t, pytest_t.get("ini_options", {})):
            _paths(acc, here, table.get("pythonpath", table.get("python_paths", [])))
            _opts(acc, here, table.get("addopts"))
        tox = tool.get("tox", {}) if path.casefold().endswith("pyproject.toml") else doc
        envs = [tox.get("env_run_base", {}), *tox.get("env", {}).values()]
        for env in envs:
            sets = env.get("set_env", {})
            items = sets.items() if isinstance(sets, dict) else (s.split("=", 1) for s in sets)
            for key, value in items:
                _env(acc, here, key.strip(), value)
            for argv in env.get("commands", []):
                _command(acc, here, [str(a) for a in argv])
        return
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    for section in parser.sections():
        if section in ("pytest", "tool:pytest"):
            for key in ("pythonpath", "python_paths"):
                _paths(acc, here, parser.get(section, key, fallback="").split())
            _opts(acc, here, parser.get(section, "addopts", fallback=None))
        elif section.removeprefix("tox:").startswith("testenv"):
            for key in ("setenv", "set_env"):
                for line in parser.get(section, key, fallback="").splitlines():
                    if "=" in line and not line.strip().startswith("file|"):
                        name, _, value = line.partition("=")
                        _env(acc, here, name.strip(), value.strip())
            for line in parser.get(section, "commands", fallback="").splitlines():
                _command(acc, here, shlex.split(line))


def _paths(acc: _Acc, here: str, values) -> None:
    for value in [values] if isinstance(values, str) else values:
        for part in value.split():
            acc.root(1, posixpath.join(here, part))


def _env(acc: _Acc, here: str, key: str, value: str) -> None:
    if key == "PYTEST_ADDOPTS":
        _opts(acc, here, value)
    elif key == "PYTHONPATH":
        for part in re.split(r"\{:\}|[:;]", value):
            part = re.sub(r"\{(toxinidir|tox_root)\}/?", "", part.strip())
            if any(c in part for c in "${%") or part.startswith("/"):
                acc.widen(f"PYTHONPATH part {part!r} is built at run time")
            elif part:
                acc.root(1, posixpath.join(here, part))


def _command(acc: _Acc, here: str, argv: list[str]) -> None:
    for i, word in enumerate(argv):
        if word.rsplit("/", 1)[-1] in ("pytest", "py.test"):
            _opts(acc, here, " ".join(shlex.quote(w) for w in argv[i + 1 :]))
            return


def _opts(acc: _Acc, here: str, value) -> None:
    if value is None:
        return
    items = [value] if isinstance(value, str) else value
    for item in items:
        if not isinstance(item, str):
            acc.widen("an option item is not a string")
            continue
        for name in _ARGFILE.findall(item):
            for cand in {
                posixpath.normpath(posixpath.join(here, name)),
                posixpath.normpath(name),
            }:
                if cand in acc.tree:
                    acc.widen(f"argument file {cand}")
                    lines = _blob(acc, cand).decode("utf-8").splitlines()
                    _tokens(acc, here, [ln.strip() for ln in lines if ln.strip()])
        try:
            _tokens(acc, here, shlex.split(item))
        except ValueError:
            acc.widen("pytest options cannot be split")


def _tokens(acc: _Acc, here: str, tokens: list[str]) -> None:
    for i, tok in enumerate(tokens):
        nxt = tokens[i + 1] if i + 1 < len(tokens) else ""
        if tok.startswith("--"):
            name, eq, val = tok.partition("=")
            if name in ("--config-file", "--rootdir", "--override-ini"):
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
        _paths(acc, here, paths)


def _implicit(tree: dict[str, str]) -> set[str]:
    found = set()
    for path in tree:
        if _TEST_LEAF.fullmatch(path.rsplit("/", 1)[-1]):
            parts = path.split("/")[:-1]
            while parts and "/".join([*parts, "__init__.py"]) in tree:
                parts.pop()
            found.add(_fold("/".join(parts)))
    return found

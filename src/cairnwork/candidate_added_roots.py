"""Directories a tree may put on the import path, for the added-module shadow gate (#2045, D2).

A reader only. ``wide`` is set by any path write the reader cannot follow."""

from __future__ import annotations

import configparser
import posixpath
import re
import shlex
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

from cairnwork.candidate_added_writers import scan_sources
from cairnwork.candidate_pytest_shapes import selected_pytest_configs
from cairnwork.candidate_run_shapes import argv_pytest_args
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
_WIDE_ENV = frozenset({"PYTEST_PLUGINS", "PYTHONHOME", "PYTHONUSERBASE", "PYTHONSTARTUP"})
_CD_KEYS = ("changedir", "change_dir")
_TOX_DIR = re.compile(r"\{(?:toxinidir|tox_root)\}/?")
_POSARGS = re.compile(r"\{posargs:([^{}]*)\}")
_ERRORS = (GitCommandError, UnicodeError, ValueError, TypeError, AttributeError, KeyError)
_PARSE = (configparser.Error, tomllib.TOMLDecodeError, MemoryError, RecursionError)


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
    lanes: tuple[list[str], list[str], list[str]] = field(default_factory=lambda: ([], [], []))
    plugins: set[str] = field(default_factory=set)
    reasons: list[str] = field(default_factory=list)
    seen: set[str] = field(default_factory=set)
    cwds: set[str] = field(default_factory=set)  # tox changedir values, relative to the root

    @property
    def roots(self) -> list[str]:
        return [r for lane in self.lanes for r in lane]

    def widen(self, why: str) -> None:
        self.reasons.append(why)

    def root(self, lane: int, path: str) -> None:  # 0: inserted, 1: config / env, 2: appended
        if (root := _inside(path)) is not None:
            self.lanes[lane].append(root)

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
    accs = [_collect(repo, commit, frozenset())]
    if test_commit is not None:
        accs.append(_collect(repo, test_commit, frozenset(accs[0].tree.items())))
    given = [r for r in map(_inside, import_paths) if r is not None]
    lanes = [[r for acc in accs for r in acc.lanes[i]] for i in range(3)]
    ordered = list(dict.fromkeys([*lanes[0], *lanes[1], *given, *lanes[2]]))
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


def _collect(repo: Path, commit: str, known: frozenset[tuple[str, str]]) -> _Acc:
    """Reads the pytest configs pytest really picks (shared helper) and the root tox config."""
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
        except (*_ERRORS, *_PARSE):
            acc.widen(f"config {cfg.path} cannot be read")
    for path in acc.tree:
        leaf = _fold(path.rpartition("/")[2])
        if leaf not in _TOX_FILES:
            continue
        try:
            text = acc.text(path)
            if (
                path != leaf or leaf == "setup.cfg"
            ):  # a tox file below the root is not read: any env or command widens
                if _TOX_KEYS.search(text):
                    acc.widen(f"tox config {path} is not read")
            else:
                _tox(acc, leaf, text)
        except (*_ERRORS, *_PARSE):
            acc.widen(f"config {path} cannot be read")
    links = _link_paths(repo, commit)
    sources: dict[str, list[str]] = {}
    for path, oid in acc.tree.items():
        if path.casefold().endswith(".py") and path in links:
            acc.widen(f"source {path} is a symlink")  # its target is not read as this path
        elif (
            path.casefold().endswith(".py") and (path, oid) not in known
        ):  # test_commit: changed only
            sources.setdefault(oid, []).append(path)
    scan_sources(repo, sources, acc)
    return acc


def _link_paths(repo, commit: str) -> frozenset[str]:
    items = read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0")
    return frozenset(
        i.split(b"\t", 1)[1].decode("utf-8", "surrogateescape")
        for i in items
        if i.startswith(b"120000 ")
    )


def _tox(acc: _Acc, leaf: str, text: str) -> None:
    if not leaf.endswith(".toml"):
        return _tox_ini(acc, text)
    doc = tomllib.loads(text)
    tox = doc.get("tool", {}).get("tox", {}) if leaf == "pyproject.toml" else doc
    if "legacy_tox_ini" in tox:
        _tox_ini(acc, tox["legacy_tox_ini"])
    _cwds(acc, tox)
    _tox_table(acc, tox)


def _cwd(acc: _Acc, value) -> None:
    text = _TOX_DIR.sub("", value) if isinstance(value, str) else "{"
    root = _inside(text or ".") if not any(c in text for c in "{}$%") else None
    if root is None:
        acc.widen(f"tox changedir {value!r} is built at run time or leaves the repository")
    else:
        acc.cwds.add(root)


def _cwds(acc: _Acc, table: dict) -> None:
    for key, value in table.items():
        if key in _CD_KEYS:
            _cwd(acc, value)
        elif isinstance(value, dict):
            _cwds(acc, value)


def _tox_table(acc: _Acc, table: dict) -> None:
    """Every ``set_env`` / ``commands*`` key at any depth (``env_run_base``, ``env_base``, ...)."""
    for key, value in table.items():
        if key in ("set_env", "setenv"):
            if isinstance(value, dict) and "file" in value:
                acc.widen("tox set_env reads an environment file")
            items = value.items() if isinstance(value, dict) else (s.split("=", 1) for s in value)
            for name, val in items:
                _env(acc, name.strip(), val)
        elif key.startswith("commands"):
            for argv in value:
                _command(acc, [w for word in argv for w in _word(acc, word)])
        elif isinstance(value, dict):
            _tox_table(acc, value)


def _word(acc: _Acc, word) -> list[str]:
    if isinstance(word, dict) and word.get("replace") == "posargs" and "default" in word:
        default = word["default"]
        return [_subst(acc, w) for w in default] if isinstance(default, list) else _bad(acc)
    return [_subst(acc, word)] if isinstance(word, str) else _bad(acc)


def _bad(acc: _Acc) -> list[str]:
    acc.widen("a tox command word cannot be read")
    return []


def _subst(acc: _Acc, text: str) -> str:
    """Expands what tox expands exactly (the root, a ``posargs`` default); any other ``{...}``,
    ``[]`` or ``$`` is built at run time, so it widens."""
    text = _POSARGS.sub(lambda m: m[1], _TOX_DIR.sub("", text))
    if any(c in text for c in "{}$") or text == "[]":
        acc.widen(f"tox text {text!r} is built at run time")
    return text


def _tox_ini(acc: _Acc, text: str) -> None:
    """Every section, since ``{[name]key}`` may pull any of them in; a factor prefix is dropped."""
    doc = configparser.RawConfigParser()
    doc.read_string(text)
    for section in doc.sections():
        for key in _CD_KEYS:
            if doc.has_option(section, key):
                _cwd(acc, doc.get(section, key))
    for section in doc.sections():
        for key, value in doc.items(section):
            if key in ("setenv", "set_env") or key.startswith("commands"):
                if "{[" in value:
                    acc.widen(f"tox {section}.{key} refers to another section")
                for line in value.splitlines():
                    name, eq, val = line.partition("=")
                    if key.startswith("commands"):
                        _command(
                            acc, [_subst(acc, w) for w in shlex.split(_POSARGS.sub(r"\1", line))]
                        )
                    elif line.strip().startswith("file|"):
                        acc.widen(f"tox {section} reads an environment file")
                    elif eq:
                        _env(acc, name.rpartition(":")[2].strip(), val.strip())


def _paths(acc: _Acc, here: str, parts: Iterable[str]) -> None:
    for part in parts:
        root = _inside(posixpath.join(here, part))
        if root is None:
            acc.widen(f"pythonpath {part!r} leaves the repository")
        else:
            acc.lanes[1].append(root)


def _env(acc: _Acc, key: str, value) -> None:
    value = _TOX_DIR.sub("", value) if isinstance(value, str) else "{"
    if key == "PYTHONPATH":
        value = value.replace("{:}", ":")
    if any(c in value for c in "{}") or key in _WIDE_ENV:
        acc.widen(f"tox env {key} is built at run time or changes imports")
    elif key == "PYTEST_ADDOPTS":
        _opts(acc, "", [value])
    elif key == "PYTHONPATH":
        for part in value.split(":"):
            if any(c in part for c in "$%; \t") or part.startswith("/"):
                acc.widen(f"PYTHONPATH part {part!r} is built at run time or absolute")
            elif part.strip():
                for here in {"", *acc.cwds}:
                    _paths(acc, here, [part.strip()])


def _command(acc: _Acc, argv: list[str]) -> None:
    args = argv_pytest_args(list(argv))  # the shared judgment of what a command runs
    if args is None:
        if any(w.startswith("@") for w in argv):
            acc.widen("a tox command takes an argument file for a program that cannot be read")
    elif None in args:
        acc.widen("a pytest command cannot be read")
    else:
        _opts(acc, "", [shlex.join(a for a in args if a is not None)])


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

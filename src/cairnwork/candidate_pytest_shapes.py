"""#2045 shared shape check: which pytest config is live. A config pytest never picks counts
for nothing; a picked config pytest may read otherwise (unreadable, a symlink, a case twin, a
pytest.toml beside a pytest.ini) is reported so the caller fails closed. The call shapes
(environment writes, pytest runs) are in candidate_call_shapes, the next PRs of the stack."""

from __future__ import annotations

import configparser
import shlex
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

PYTEST_FILES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml")
PYTEST_FILES += ("tox.ini", "setup.cfg")  # pytest's inifile order in one folder
_KINDS = (PYTEST_FILES[:2], PYTEST_FILES[2:4])  # main's refuse_both_kinds: toml kind, ini kind
_ERRORS = (GitCommandError, UnicodeError, ValueError, TypeError, AttributeError, RecursionError)
_PARSE = (configparser.Error, tomllib.TOMLDecodeError, MemoryError)
Found = tuple[tuple["PytestConfig", ...], tuple[str, ...]]


@dataclass(frozen=True)
class PytestConfig:
    path: str  # the config file pytest picks
    here: str  # its folder (pytest's rootdir), where relative pythonpath entries start
    pythonpath: tuple[str, ...]
    addopts: tuple[str, ...]  # one item per list entry, or the whole ini value


def selected_pytest_configs(repo, commit: str, tree: Iterable[str]) -> Found:
    """The configs pytest picks for a run on the repository or on any file in ``tree`` (a run
    can name any file, and ``python_files`` can match any name): for every folder in the tree,
    and every folder above it, the nearest folder at or above it with a config pytest accepts,
    first in pytest's file order. Every folder counts, one holding only a config too, since a run
    may name it (``pytest a`` reads a/pytest.ini). Also returns why a picked config may be read
    otherwise than here (see the module docstring)."""
    paths = list(tree)
    names: dict[str, list[str]] = {}
    for path in paths:
        names.setdefault(path.casefold(), []).append(path)
    # every entry's folder is a start; a config in an ancestor is reached by the walk up below, and
    # a config's own folder is a start, so ancestors of a start need no entry of their own
    starts = {""} | {path.rpartition("/")[0] for path in paths}
    reasons: list[str] = []
    cache: dict[str, PytestConfig | None] = {}
    picked: dict[str, PytestConfig] = {}
    for here in sorted(starts):
        while (found := _pick(repo, commit, names, here, reasons, cache)) is None and here:
            here = here.rpartition("/")[0]
        if found is not None:
            picked[found.path] = found
    return tuple(picked.values()), tuple(dict.fromkeys(reasons))


def _pick(repo, commit, names, here, reasons, cache) -> PytestConfig | None:
    if here in cache:
        return cache[here]
    cache[here] = None
    found = {leaf: names.get(f"{here}/{leaf}".casefold().lstrip("/"), []) for leaf in PYTEST_FILES}
    if all(any(found[leaf] for leaf in kind) for kind in _KINDS):
        reasons.append(f"a pytest.toml and a pytest.ini in {here or '.'}: one would be ignored")
    for leaf, paths in found.items():
        if not paths:
            continue
        exact = f"{here}/{leaf}".lstrip("/")
        path = exact if exact in paths else paths[0]
        if len(paths) > 1:
            reasons.append(f"config {path} has a case twin")
        elif path != exact:
            reasons.append(f"config {path} is named in another case")
        try:
            _regular(repo, commit, path)
            text = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
            tables = _tables(leaf, text)
        except (*_ERRORS, *_PARSE):
            reasons.append(f"config {path} cannot be read")
            tables = ((), ())
        if tables is not None:
            cache[here] = PytestConfig(path, here, *tables)
            break
    return cache[here]


def _regular(repo, commit: str, path: str) -> None:
    """A symlink (or a submodule) config is read by pytest through its target: not read here."""
    folder, _, leaf = path.rpartition("/")
    listing = read_git_bytes(repo, "ls-tree", "-z", f"{commit}:{folder}").split(b"\0")
    want = leaf.encode("utf-8", "surrogateescape")
    for entry in listing:
        meta, _, name = entry.partition(b"\t")  # a name may hold a tab: split at the first one only
        if name == want and meta.startswith(b"100"):
            return
    raise ValueError(f"config {path} is not a regular file")


def _tables(leaf: str, text: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    if leaf.endswith(".toml"):
        table = _toml(leaf, tomllib.loads(text))
        if table is None:
            return None
        return tuple(_paths(table.get("pythonpath"))), tuple(_strings(table.get("addopts")))
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    section = "tool:pytest" if leaf == "setup.cfg" else "pytest"
    if not parser.has_section(section):
        return None if leaf in ("tox.ini", "setup.cfg") else ((), ())
    if parser.has_option(section, "python_paths"):
        raise ValueError("python_paths is a plugin option, not pytest's")
    paths = shlex.split(parser.get(section, "pythonpath", fallback=""))
    addopts = parser.get(section, "addopts", fallback=None)
    return tuple(paths), () if addopts is None else (addopts,)


def _toml(leaf: str, doc: dict) -> dict | None:
    """pytest.toml reads ``[pytest]``; pyproject.toml as main's ``_pyproject`` (#928): a
    ``[tool.pytest]`` key besides ``ini_options`` makes it live and wins over an empty
    ``ini_options``; an empty ``[tool.pytest]`` is no config (tox.ini, setup.cfg come next); an
    ``ini_options`` table, even empty, is live; both non-empty is pytest's usage error."""
    if leaf != "pyproject.toml":
        return _checked(doc.get("pytest", {}))
    top = doc.get("tool", {}).get("pytest")
    if top is None:
        return None
    native = {k: v for k, v in _checked(top).items() if k != "ini_options"}
    if native and top.get("ini_options"):
        raise ValueError("both [tool.pytest] and [tool.pytest.ini_options] are set")
    return native or (_checked(top["ini_options"]) if "ini_options" in top else None)


def _checked(table) -> dict:
    if not isinstance(table, dict):
        raise TypeError("a pytest table is not a table")
    if "python_paths" in table:
        raise ValueError("python_paths is a plugin option, not pytest's")
    return table


def _paths(value) -> list[str]:
    """pytest splits a pythonpath string like a shell and takes list items whole."""
    return shlex.split(value) if isinstance(value, str) else _strings(value)


def _strings(value) -> list[str]:
    items = [] if value is None else [value] if isinstance(value, str) else list(value)
    if not all(isinstance(item, str) for item in items):
        raise TypeError("a pytest option is not text")
    return items

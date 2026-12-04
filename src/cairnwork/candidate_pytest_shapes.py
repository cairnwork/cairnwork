"""#2045 shared shape check: which pytest config is live. A config pytest never picks counts
for nothing; a picked config that cannot be read is reported so the caller fails closed.
The call shapes (environment writes, pytest runs) are in the next PR of the stack."""

from __future__ import annotations

import configparser
import re
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

PYTEST_FILES = ("pytest.toml", ".pytest.toml", "pytest.ini", ".pytest.ini", "pyproject.toml")
PYTEST_FILES += ("tox.ini", "setup.cfg")  # pytest's inifile order in one folder
_TEST_LEAF = re.compile(r"(test_.*|.*_test|conftest)\.py")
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
    """The configs pytest picks for a run on the repository or on any test file in ``tree``: the
    nearest folder above the run with a config pytest accepts, first in pytest's file order. A
    config in any other folder is never live. Also returns why a picked config is unreadable."""
    names = {path.casefold(): path for path in tree}
    starts = {""}
    for path in names.values():
        here, _, leaf = path.rpartition("/")
        if _TEST_LEAF.fullmatch(leaf):
            parts = here.split("/") if here else []
            starts.update("/".join(parts[:i]) for i in range(len(parts) + 1))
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
    for leaf in PYTEST_FILES:
        path = names.get(f"{here}/{leaf}".lstrip("/"))
        if path is None:
            continue
        if not path.endswith(leaf):
            reasons.append(f"config {path} is named in another case")
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
            tables = _tables(leaf, text)
        except (*_ERRORS, *_PARSE):
            reasons.append(f"config {path} cannot be read")
            tables = ((), ())
        if tables is not None:
            cache[here] = PytestConfig(path, here, *tables)
            break
    return cache[here]


def _tables(leaf: str, text: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    if leaf.endswith(".toml"):
        doc = tomllib.loads(text)
        top = doc.get("tool", {}).get("pytest") if leaf == "pyproject.toml" else doc.get("pytest")
        if top is None:
            return None if leaf == "pyproject.toml" else ((), ())
        tables = [top, top.get("ini_options", {})]
        if any("python_paths" in t for t in tables):
            raise ValueError("python_paths is a plugin option, not pytest's")
        paths = [p for t in tables for p in _strings(t.get("pythonpath"))]
        addopts = [a for t in tables for a in _strings(t.get("addopts"))]
        return tuple(w for p in paths for w in p.split()), tuple(addopts)
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    section = "tool:pytest" if leaf == "setup.cfg" else "pytest"
    if not parser.has_section(section):
        return None if leaf in ("tox.ini", "setup.cfg") else ((), ())
    if parser.has_option(section, "python_paths"):
        raise ValueError("python_paths is a plugin option, not pytest's")
    paths = [parser.get(section, "pythonpath", fallback="")]
    addopts = parser.get(section, "addopts", fallback=None)
    return tuple(" ".join(paths).split()), () if addopts is None else (addopts,)


def _strings(value) -> list[str]:
    items = [] if value is None else [value] if isinstance(value, str) else list(value)
    if not all(isinstance(item, str) for item in items):
        raise TypeError("a pytest option is not text")
    return items

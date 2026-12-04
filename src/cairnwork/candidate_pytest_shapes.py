"""#2045 shared shape checks: which pytest config is live, and which calls really write a process
environment or start pytest. Data never passed on (a constant, a docstring) counts for nothing; a
shape whose content cannot be seen is reported (a None key or word) so the caller fails closed."""

from __future__ import annotations

import ast
import configparser
import re
import shlex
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
_ENVIRON = frozenset({"os.environ", "session.env"})  # session: the nox session argument
_RUNNERS = {f"subprocess.{f}" for f in ("run", "Popen", "call", "check_call", "check_output")}
_RUNNERS |= {"session.run", "session.run_install", "session.install"}
_SHELLS = frozenset({"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"})
Pair = tuple[str | None, ast.expr | None]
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
        paths = [p for t in tables for p in _strings(t.get("pythonpath", t.get("python_paths")))]
        addopts = [a for t in tables for a in _strings(t.get("addopts"))]
        return tuple(w for p in paths for w in p.split()), tuple(addopts)
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    section = "tool:pytest" if leaf == "setup.cfg" else "pytest"
    if not parser.has_section(section):
        return None if leaf in ("tox.ini", "setup.cfg") else ((), ())
    paths = [parser.get(section, k, fallback="") for k in ("pythonpath", "python_paths")]
    addopts = parser.get(section, "addopts", fallback=None)
    return tuple(" ".join(paths).split()), () if addopts is None else (addopts,)


def _strings(value) -> list[str]:
    items = [] if value is None else [value] if isinstance(value, str) else list(value)
    if not all(isinstance(item, str) for item in items):
        raise TypeError("a pytest option is not text")
    return items


def import_aliases(module: ast.AST) -> dict[str, str]:
    """Local name to dotted name for each import (``import os as o`` gives ``o: os``)."""
    names: dict[str, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                names[a.asname or top] = a.name if a.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                names[a.asname or a.name] = f"{node.module}.{a.name}"
    return names


def qualname(node: ast.AST, aliases: dict[str, str]) -> str | None:
    """Dotted name of a Name / Attribute chain with import renames undone; None otherwise."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def _text(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def env_writes(node: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    """``(key, value)`` pairs a statement or call writes to a process environment: stores into
    ``os.environ`` / nox ``session.env``, their ``update`` / ``setdefault``, ``os.putenv``,
    ``monkeypatch.setenv``, and ``env=`` of a subprocess or ``session.run``. A None key means the
    content cannot be seen (``update(variable)``, ``env=variable``, ``**spread``)."""
    if isinstance(node, ast.Assign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [
            (_text(t.slice), node.value)
            for t in targets
            if isinstance(t, ast.Subscript) and qualname(t.value, aliases) in _ENVIRON
        ]
    if not isinstance(node, ast.Call):
        return []
    name = qualname(node.func, aliases) or ""
    owner, _, verb = name.rpartition(".")
    setter = owner in _ENVIRON and verb in ("setdefault", "__setitem__")
    if setter or name == "os.putenv" or verb == "setenv":
        args = [*node.args, None, None]
        return [(_text(args[0]), args[1])]
    if owner in _ENVIRON and verb == "update":
        keywords = [(k.arg, k.value) for k in node.keywords]
        return [pair for arg in node.args for pair in _mapping(arg, aliases)] + keywords
    if name in _RUNNERS or name.startswith(("os.exec", "os.spawn")):
        return [
            pair for k in node.keywords if k.arg == "env" for pair in _mapping(k.value, aliases)
        ]
    return []


def _mapping(node: ast.expr, aliases: dict[str, str]) -> list[Pair]:
    """Entries of a mapping that is written to an environment; ``os.environ`` itself adds none."""
    if isinstance(node, ast.Constant) and node.value is None:
        return []
    if isinstance(node, ast.Dict):
        pairs = zip(node.keys, node.values, strict=True)
        return [
            p for k, v in pairs for p in (_mapping(v, aliases) if k is None else [(_text(k), v)])
        ]
    called = qualname(node.func, aliases) if isinstance(node, ast.Call) else None
    if isinstance(node, ast.Call) and called == "dict":
        keywords = [(k.arg, k.value) for k in node.keywords]
        return [pair for arg in node.args for pair in _mapping(arg, aliases)] + keywords
    if called == "os.environ.copy" or qualname(node, aliases) in _ENVIRON:
        return []
    return [(None, None)]


def command_argv(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Words of the command a subprocess / ``session.run`` / ``os.system`` call really runs: text
    for a constant word, None for any other; ``[None]`` when the command cannot be seen at all.
    None when the call runs no command."""
    name = qualname(node.func, aliases) or ""
    if name not in _RUNNERS and name not in _SHELLS:
        return None
    shell = name in _SHELLS or any(
        k.arg == "shell" and not (isinstance(k.value, ast.Constant) and not k.value.value)
        for k in node.keywords
    )
    first = node.args[0] if node.args else None
    if name.startswith("session."):
        words: list[ast.expr] = list(node.args)
    elif isinstance(first, ast.List | ast.Tuple):
        words = list(first.elts)
    elif first is not None and _text(first) is not None:
        words, shell = [first], True
    else:
        return [None]
    return _split([_text(w) for w in words], shell)


def _split(words: list[str | None], shell: bool) -> list[str | None]:
    if not shell:
        return words
    try:
        return [part for w in words for part in ([None] if w is None else shlex.split(w))]
    except ValueError:
        return [None]


def pytest_args(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Arguments a call really passes to pytest: ``pytest.main(...)``, or a command whose word is
    ``pytest`` / ``py.test`` (also after ``-m``). Same None rules as :func:`command_argv`."""
    if qualname(node.func, aliases) == "pytest.main":
        given = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "args")]
        if not given:
            return []
        if isinstance(given[0], ast.List | ast.Tuple):
            return [_text(e) for e in given[0].elts]
        return _split([_text(given[0])], True)
    argv = command_argv(node, aliases)
    if argv is None or argv == [None]:
        return argv
    for i, word in enumerate(argv):
        if word is not None and word.rsplit("/", 1)[-1] in ("pytest", "py.test"):
            return argv[i + 1 :]
    return None

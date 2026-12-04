"""Doctest collection that pytest may enable: its text and docstring examples then run as code."""

from __future__ import annotations

import ast
import configparser
import fnmatch
import re
import shlex
import tomllib

from cairnwork.candidate_stdlib_imports import (
    _CONFIGS,
    _has_doctest_addopts,
    _ini_pytest_options,
    _toml_pytest_options,
)
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_NAME = re.compile(
    r"doctest[-_]?(modules|glob)|DoctestModule|DoctestTextfile|_pytest\.doctest", re.IGNORECASE
)
_TEXT_GLOB = "test*.txt"  # pytest's default --doctest-glob
_ENTRY_POINT_FILES = {"pyproject.toml", "setup.cfg", "setup.py"}
# Hooks that only report or run tests; any other pytest_* hook may change what is collected.
_SAFE_HOOKS = {
    "pytest_addoption",
    "pytest_report_header",
    "pytest_terminal_summary",
    "pytest_runtest_logreport",
}
_FAILURES = (
    GitCommandError,
    OSError,
    ValueError,  # includes UnicodeError
    SyntaxError,
    MemoryError,
    RecursionError,
    LookupError,
    configparser.Error,
    tomllib.TOMLDecodeError,
)


def doctest_enabled(repo, commit: str, tree: dict[str, str]) -> bool:
    """True when the tree may run doctests this gate cannot prove harmless. Fails closed."""
    try:
        return _doctest_enabled(repo, commit, tree)
    except _FAILURES:
        return True


def _doctest_enabled(repo, commit: str, tree: dict[str, str]) -> bool:
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if fnmatch.fnmatchcase(leaf, _TEXT_GLOB) and _text_may_run(_blob(repo, commit, path)):
            return True
        if leaf in _ENTRY_POINT_FILES and b"pytest11" in _blob(repo, commit, path).lower():
            return True
        if leaf in _CONFIGS and _config_launches(_blob(repo, commit, path).decode("utf-8"), leaf):
            return True
    pending = [p for p in sorted(tree) if p.rsplit("/", 1)[-1].casefold() == "conftest.py"]
    seen: set[str] = set()
    while pending:
        path = pending.pop()
        if path in seen:
            continue
        seen.add(path)
        found = _python_signal(_blob(repo, commit, path))
        if found is None:
            return True
        for name in found:
            files = _plugin_files(tree, name)
            if not files:
                return True  # installed or computed plugin: its source cannot be inspected
            pending.extend(files)
    return False


def _config_launches(text: str, leaf: str) -> bool:
    parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
    for table in parse(text):
        addopts = table.get("addopts", "")
        if _has_doctest_addopts(addopts) or table.get("doctest_glob") or _addopts_plugins(addopts):
            return True
    return False


def _text_may_run(raw: bytes) -> bool:
    """A default-glob text file can only run examples if it has a prompt line; any encoding
    this cannot read as plain ASCII-compatible text counts as one."""
    return b"\x00" in raw or b">>>" in raw or not _decodes(raw)


def _decodes(raw: bytes) -> bool:
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _blob(repo, commit: str, path: str) -> bytes:
    return read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")


def _addopts_plugins(addopts: object) -> set[str]:
    """Modules loaded by ``-p`` in addopts (string or TOML list); ``no:`` switches are skipped."""
    words = [str(w) for w in addopts] if isinstance(addopts, list) else shlex.split(str(addopts))
    names = set()
    for index, word in enumerate(words):
        name = ""
        if word == "-p" and index + 1 < len(words):
            name = words[index + 1]
        elif word.startswith("-p") and not word.startswith("-p="):
            name = word[2:]
        if name and not name.startswith("no:"):
            names.add(name)
    return names


def _plugin_files(tree: dict[str, str], name: str) -> list[str]:
    stem = name.replace(".", "/")
    wanted = (f"{stem}.py", f"{stem}/__init__.py")
    return [p for p in sorted(tree) if any(p == w or p.endswith("/" + w) for w in wanted)]


def _python_signal(raw: bytes) -> list[str] | None:
    """None when the module turns doctest on; else the plugin modules it loads."""
    tree = ast.parse(raw)
    skipped: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_off(node.value):
            skipped |= {id(n) for target in node.targets for n in ast.walk(target)}
        elif isinstance(node, ast.Call) and len(node.args) > 2 and _is_off(node.args[2]):
            skipped |= {id(n) for n in ast.walk(node)}  # setattr(option, "doctestmodules", False)
    plugins: list[str] = []
    if _unsafe_shape(tree):
        return None
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        loaded = _loaded_plugins(node)
        if loaded is not None:
            if not loaded:
                return None
            plugins.extend(loaded)
        elif _mentions_doctest(node):
            return None
    return plugins


def _unsafe_shape(tree: ast.Module) -> bool:
    """Fail closed: a hook outside the report-only allowlist, any use of ``config.option`` other
    than reading one of its attributes, or a ``pytest_plugins`` that is not a plain literal."""
    parents = {id(c): n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name.startswith("pytest_") and node.name not in _SAFE_HOOKS:
                return True
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign, ast.NamedExpr)):
            if any(isinstance(n, ast.Name) and n.id == "pytest_plugins" for n in ast.walk(node)):
                return True
        elif isinstance(node, ast.Attribute) and node.attr in ("option", "__dict__"):
            parent = parents.get(id(node))
            if not (
                node.attr == "option"
                and isinstance(parent, ast.Attribute)
                and isinstance(parent.ctx, ast.Load)
                and not isinstance(parents.get(id(parent)), ast.Call)
                and parent.attr != "__dict__"
            ):
                return True
        elif isinstance(node, ast.Constant) and node.value in ("option", "pytest_plugins"):
            if not isinstance(parents.get(id(node)), (ast.Expr, ast.Attribute)):
                return True  # getattr(config, "option"), globals()["pytest_plugins"], ...
    return False


def _loaded_plugins(node: ast.AST) -> list[str] | None:
    """Plugin modules a ``pytest_plugins`` assignment or ``import_plugin`` call names; [] when the
    names are not literal (unknown code may load a doctest switch); None when node is neither."""
    if isinstance(node, ast.Assign) and any(
        isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in node.targets
    ):
        value: ast.AST | None = node.value
    elif isinstance(node, ast.Call) and _call_name(node) == "import_plugin":
        value = node.args[0] if node.args else None
    else:
        return None
    if isinstance(value, ast.Constant) and isinstance(value.value, str):
        return [value.value]
    if isinstance(value, (ast.List, ast.Tuple)) and value.elts:
        items = [e.value for e in value.elts if isinstance(e, ast.Constant)]
        names = [i for i in items if isinstance(i, str)]
        if len(names) == len(value.elts):
            return names
    return [] if value is not None and not _empty(value) else None


def _empty(node: ast.AST) -> bool:
    return isinstance(node, (ast.List, ast.Tuple)) and not node.elts


def _mentions_doctest(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(_NAME.search(node.value))
    text = {
        ast.Attribute: lambda n: n.attr,
        ast.Name: lambda n: n.id,
        ast.ImportFrom: lambda n: n.module or "",
        ast.alias: lambda n: n.name,
    }.get(type(node))
    return bool(text and _NAME.search(text(node)))


def _is_off(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and not node.value


def _call_name(call: ast.Call) -> str:
    func = call.func
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")

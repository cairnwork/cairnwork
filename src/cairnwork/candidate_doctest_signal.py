"""Doctest collection that pytest may enable: its text and docstring examples then run as code."""

from __future__ import annotations

import ast
import codecs
import configparser
import doctest
import fnmatch
import re
import shlex
import tomllib

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_stdlib_imports import (
    _CONFIGS,
    _has_doctest_addopts,
    _has_program_launcher,
    _ini_pytest_options,
    _toml_pytest_options,
)
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_NAME = re.compile(
    r"doctest[-_]?(modules|glob)|DoctestModule|DoctestTextfile|_pytest\.doctest", re.IGNORECASE
)
_TEXT_GLOB = "test*.txt"  # pytest's default --doctest-glob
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
    encoding, plugins = "utf-8", set()
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf not in _CONFIGS:
            continue
        text = _blob(repo, commit, path).decode("utf-8")
        parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
        for table in parse(text):
            addopts = table.get("addopts", "")
            if _has_doctest_addopts(addopts) or table.get("doctest_glob"):
                return True
            encoding = str(table.get("doctest_encoding") or encoding)
            plugins |= _addopts_plugins(addopts)
    codecs.lookup(encoding)
    pending, seen = sorted(plugins), set()
    for path in sorted(tree):
        if path.rsplit("/", 1)[-1].casefold() == "conftest.py":
            found = _python_signal(_blob(repo, commit, path))
            if found is None:
                return True
            pending.extend(found)
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        for path in _plugin_files(tree, name):
            found = _python_signal(_blob(repo, commit, path))
            if found is None:
                return True
            pending.extend(found)
    return any(
        _text_launches(_blob(repo, commit, path), encoding)
        for path in sorted(tree)
        if fnmatch.fnmatchcase(path.rsplit("/", 1)[-1].casefold(), _TEXT_GLOB)
    )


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


def _text_launches(raw: bytes, encoding: str) -> bool:
    """Run doctest's own parser over a text file; only examples Python can compile can execute."""
    text = raw.decode(encoding)  # a decode failure propagates: the caller fails closed
    try:
        examples = doctest.DocTestParser().get_examples(text)
    except ValueError:
        return False  # doctest itself refuses the file, so nothing in it runs
    sources = []
    for example in examples:
        try:
            ast.parse(example.source, mode="single")
        except (SyntaxError, ValueError):
            continue  # reported as a failing example, never executed
        sources.append(example.source)
    if not sources:
        return False
    joined = "\n".join(sources)  # examples share one namespace, so imports carry across them
    tree = ast.parse(joined)
    # The word "subprocess" alone counts as a path write to the scanner; the launcher check
    # judges those calls by the program they start, so it is not counted twice.
    return _has_program_launcher(tree) or writes_import_path(
        joined.replace("subprocess", "sub_process").encode()
    )

"""Doctest collection that pytest may enable: its text and docstring examples then run as code."""

from __future__ import annotations

import ast
import codecs
import configparser
import fnmatch
import re
import shlex
import tomllib

from cairnwork.candidate_doctest_hooks import PLAIN_ACTIONS, reserved, squash, unsafe_hook_use
from cairnwork.candidate_stdlib_imports import (
    _CONFIGS,
    _has_doctest_addopts,
    _ini_pytest_options,
    _toml_pytest_options,
)
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

_NAME = re.compile(
    r"doctest[-_]?(modules|glob|encoding)|DoctestModule|DoctestTextfile|_pytest\.doctest",
    re.IGNORECASE,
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


def _symlinks(repo, commit: str) -> set[str]:
    raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
    links = set()
    for item in raw.split(b"\0"):
        if item.startswith(b"120000 "):
            links.add(item.split(b"\t", 1)[1].decode("utf-8", "surrogateescape"))
    return links


def _is_pytest_input(path: str) -> bool:
    leaf = path.rsplit("/", 1)[-1].casefold()
    return (
        leaf in _CONFIGS
        or leaf in _ENTRY_POINT_FILES
        or leaf in ("conftest.py", "entry_points.txt")
        or fnmatch.fnmatchcase(leaf, _TEXT_GLOB)
    )


def _doctest_enabled(repo, commit: str, tree: dict[str, str]) -> bool:
    links = _symlinks(repo, commit)  # the gate reads link text, not the target: fail closed
    if any(_is_pytest_input(path) for path in links):
        return True
    odd_encoding = False
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf == "entry_points.txt" and b"pytest11" in _blob(repo, commit, path).lower():
            return True  # egg-info / dist-info metadata that python -m pytest loads
        if fnmatch.fnmatchcase(leaf, _TEXT_GLOB) and _text_may_run(_blob(repo, commit, path)):
            return True
        if leaf in _ENTRY_POINT_FILES and b"pytest11" in _blob(repo, commit, path).lower():
            return True
        if leaf in _CONFIGS:
            text = _blob(repo, commit, path).decode("utf-8")
            if _config_launches(text, leaf):
                return True
            odd_encoding = odd_encoding or _odd_encoding(text, leaf)
    if odd_encoding and any(_is_text_doctest_name(p) for p in tree):
        return True  # utf-7, unicode_escape ... turn plain ASCII into prompts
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
            if not files or links.intersection(files):
                return True  # installed or computed plugin: its source cannot be inspected
            pending.extend(files)
    return False


def _config_launches(text: str, leaf: str) -> bool:
    parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
    for table in parse(text):
        addopts = table.get("addopts", "")
        if _has_doctest_addopts(addopts) or table.get("doctest_glob") or _addopts_plugins(addopts):
            return True
        if _addopts_mention_doctest(addopts) or _names_text_file(addopts, table):
            return True
    return False


def _addopts_words(addopts: object) -> list[str]:
    return [str(w) for w in addopts] if isinstance(addopts, list) else shlex.split(str(addopts))


def _addopts_mention_doctest(addopts: object) -> bool:
    """C1: any addopts word that holds ``doctest`` once case and ``-``/``_`` are ignored (a
    computed conftest option can be switched on by any spelling argparse accepts). Only the
    plugin-disable spellings ``-p no:doctest`` and ``-pno:doctest`` are allowed."""
    words = _addopts_words(addopts)
    for index, word in enumerate(words):
        if "doctest" not in squash(word):
            continue
        previous = words[index - 1] if index else ""
        if word in ("no:doctest", "-pno:doctest") and (word != "no:doctest" or previous == "-p"):
            continue
        return True
    return False


def _names_text_file(addopts: object, table: dict) -> bool:
    """C2: pytest runs a ``.txt`` or ``.rst`` file named on its command line as a doctest,
    whatever the glob says. An addopts word that holds such a suffix (as a path, a node id or an
    option value) counts, and so does a ``testpaths`` entry that holds one or is a glob."""
    paths = _addopts_words(table.get("testpaths", ""))
    if any(mark in word for word in paths for mark in "*?["):
        return True
    words = [*_addopts_words(addopts), *paths]
    return any(suffix in word.casefold() for word in words for suffix in (".txt", ".rst"))


def _is_text_doctest_name(path: str) -> bool:
    return fnmatch.fnmatchcase(path.rsplit("/", 1)[-1].casefold(), _TEXT_GLOB)


def _odd_encoding(text: str, leaf: str) -> bool:
    """A doctest_encoding that is not utf-8 or ascii (an unknown codec counts as odd)."""
    parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
    for table in parse(text):
        value = table.get("doctest_encoding")
        if value is None:
            continue
        try:
            name = codecs.lookup(str(value).strip()).name
        except LookupError:
            return True
        if name not in ("utf-8", "ascii"):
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
    words = _addopts_words(addopts)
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
    for node in ast.walk(tree):  # ``x.doctestmodules = False`` switches doctest off
        if isinstance(node, ast.Assign) and _is_off(node.value):
            skipped |= {id(target) for target in node.targets}
    plugins: list[str] = []
    if _unsafe_shape(tree) or unsafe_hook_use(tree):
        return None
    for node in ast.walk(tree):
        loaded = _loaded_plugins(node)
        if loaded is not None:
            if not loaded:
                return None
            plugins.extend(loaded)
        elif id(node) not in skipped and _mentions_doctest(node):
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
            if node.attr != "option" or not _plain_option_read(node, parents):
                return True
        elif _binds_hook_name(node) or _registers_plugin(node) or _custom_option(node):
            return True
        elif isinstance(node, ast.Name) and node.id in ("setattr", "delattr"):
            if not _literal_name_call(node, parents):
                return True  # setattr(namespace, "doctest" + "modules", True), s = setattr
        elif isinstance(node, ast.Constant) and node.value in (
            "option",
            "pytest_plugins",
            "register",
        ):
            if not isinstance(parents.get(id(node)), (ast.Expr, ast.Attribute)):
                return True  # getattr(config, "option"), globals()["pytest_plugins"], ...
    return False


def _plain_option_read(node: ast.Attribute, parents: dict) -> bool:
    """``config.option.name`` read as a value: no private name, no bound method, no alias."""
    attr = parents.get(id(node))
    if not (isinstance(attr, ast.Attribute) and isinstance(attr.ctx, ast.Load)):
        return False
    if attr.attr.startswith("_") or reserved(attr.attr):
        return False  # ``file_or_dir`` and the like are live lists that pytest reads later
    outer = parents.get(id(attr))
    if isinstance(outer, ast.Call) and outer.func is attr:
        return False
    return not isinstance(
        outer, (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr, ast.Attribute, ast.Starred)
    )


def _registers_plugin(node: ast.AST) -> bool:
    """``.register(...)`` on anything, or ``import_plugin`` that is not one string literal."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute) and node.func.attr == "register":
        return True
    if _call_name(node) == "import_plugin":
        arg = node.args[0] if node.args else None
        return not (
            len(node.args) == 1
            and not node.keywords
            and isinstance(arg, ast.Constant)
            and isinstance(arg.value, str)
        )
    return False


def _custom_option(node: ast.AST) -> bool:
    """argparse imported, or a call whose ``action`` or ``dest`` is not a plain literal or whose
    keywords come from ``**mapping``: parsing addopts may then set doctestmodules."""
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[0] == "argparse" for a in node.names)
    if isinstance(node, ast.ImportFrom):
        return (node.module or "").split(".")[0] == "argparse"
    if not isinstance(node, ast.Call):
        return False
    for kw in node.keywords:
        value = kw.value.value if isinstance(kw.value, ast.Constant) else None
        if kw.arg is None or (kw.arg == "action" and value not in PLAIN_ACTIONS):
            return True
        if kw.arg == "dest" and not (isinstance(value, str) and not _NAME.search(value)):
            return True
    return False


def _literal_name_call(node: ast.Name, parents: dict) -> bool:
    """``setattr``/``delattr`` called directly with a string-literal attribute name."""
    call = parents.get(id(node))
    if not (isinstance(call, ast.Call) and call.func is node and len(call.args) >= 2):
        return False
    name = call.args[1]
    return isinstance(name, ast.Constant) and isinstance(name.value, str)


def _binds_hook_name(node: ast.AST) -> bool:
    """A pytest_* name that conftest gets from anywhere but its own ``def``: imports (named or
    star), aliases, or assignments of a value another module defines."""
    if isinstance(node, ast.ImportFrom):
        return any(a.name == "*" or a.name.startswith("pytest_") for a in node.names) or any(
            (a.asname or "").startswith("pytest_") for a in node.names
        )
    if isinstance(node, ast.Import):
        return any((a.asname or "").startswith("pytest_") for a in node.names)
    if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
        return node.id.startswith("pytest_") and node.id != "pytest_plugins"
    return isinstance(node, ast.ClassDef) and node.name.startswith("pytest_")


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

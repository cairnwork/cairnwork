"""Whether one Python source writes the import path, judged on syntax and not on words (#1948).

``candidate_stdlib_root`` asks this about the Python files of a candidate tree to decide whether a
directory with ``__init__.py`` may still be an import root. The old answer, a byte search for words
such as ``subprocess`` or ``sys.path`` (``sys_path_scan``), also fired on a comment, a docstring
or a ``subprocess`` import that only runs a program, which refused honest edits of a package
module whose tree held one such file elsewhere.

A source counts when its syntax tree

- uses the ``sys`` module under any name for anything but a ``SAFE_SYS`` attribute (``sys.path``,
  ``import sys as s``, ``from sys import path``, ``vars(sys)``, ``os.sys``), or
- holds a string, outside a docstring, that names ``PYTHONPATH``, ``pythonpath``, a ``.pth`` file,
  ``sys``, ``sys.path``, ``sys.modules``, ``meta_path`` or ``path_hooks``, or
- names ``site``, ``runpy``, ``importlib``, ``pkgutil``, ``zipimport``, ``imp`` or a startup
  module (import or attribute), ``builtins``, ``addsitedir``, a ``syspath_prepend`` /
  ``syspathinsert`` helper, ``import_module``, ``exec``, ``eval``, ``compile``, ``__import__``,
  ``pytest_plugins``, ``__path__``, ``submodule_search_locations``, or
- runs test discovery or a test runner that sets the import root (``discover``, a
  ``top_level_dir`` argument, ``unittest.main``, ``TestProgram``, ``pytest.main``), or
- launches a program or a process (``subprocess``, ``pty``, ``multiprocessing``,
  ``asyncio.create_subprocess_*``): the child puts the directory of its script on its own path,
  so a launch of ``pkg/tool.py`` makes ``pkg`` an import root despite ``__init__.py``, or
- takes a name ``sys_path_names.HELD`` lists (``sys``, ``os``, ``posix``, ``subprocess``,
  ``ctypes``, ``pickle`` ...), leading underscores aside, from another module by any ``from``
  import or as an attribute (``from random import _os as o``, ``logging.os``): that module may
  hold sys or os under it. A name of ``sys_path_names.DYNAMIC_NAMES`` / ``DYNAMIC_ATTRS`` taken by
  ``from`` import counts too, or
- starts a program (``os.system``, ``os.popen``, ``os.exec*``, ``os.spawn*``,
  ``os.posix_spawn*``, ``run_process``, ``open_process``, also by ``from`` import), or uses ``os``
  as a value (``o = os``, ``f(os)``), or writes ``os.environ`` (a store, ``update``,
  ``setdefault`` and the like, ``putenv``), or
- cannot be parsed and ``sys_path_scan`` cannot rule it out (its word and name search then
  decides, as before, so an unreadable file is never trusted).

Also a signal: any import of a ``sys_path_names.IMPORT_MODULES`` member (scripts, path or program
launchers: ``cProfile``, ``trace``, ``pdb``, ``timeit``, ``doctest``, ``pkg_resources``,
``setuptools``, ``pexpect``, ``sh``, ``ctypes`` ...), a test entry point by any spelling
(``sys_path_runners.Runners``: ``from unittest.main import main``, ``unittest.main as um``,
``from unittest import *``, ``pytest.console_main``, ``_pytest.config.main``), a ``HELD`` name as
a bare name, a string (``getattr(x, "os")``, ``vars(x)["_os"]``, ``attrgetter("subprocess")``)
or a ``case object(os=o)`` keyword, and ``from <stdlib module> import *`` when that module has no
``__all__`` (fail closed). A direct ``import pickle`` counts, as on main.

Comments and docstrings never count. A string that is an operand of a comparison does not count as
a held name (``os.name == "nt"``). The one narrowing against ``sys_path_scan`` is a
``HELD_IF_IMPORTED`` name (``config``, ``types``, ``mock``, ``util``, ``inspect``) taken from a
module of the target repository (``from app import config``, ``app.config``); the same name from
a standard-library module (``from unittest import mock``, ``logging.config``) counts. Names built
at run time beyond the ones listed are not followed, as in ``sys_path_scan``: this is not meant
to resist code written to go unseen.
"""

from __future__ import annotations

import ast
import importlib.util
import sys
import warnings
from dataclasses import dataclass
from pathlib import Path

from cairnwork.sys_path_names import (
    DYNAMIC_ATTRS,
    DYNAMIC_NAMES,
    HELD,
    HELD_IF_IMPORTED,
    IMPORT_MODULES,
    SAFE_SYS,
)
from cairnwork.sys_path_runners import Runners
from cairnwork.sys_path_scan import scan_sys_path_blob

_OS = frozenset({"os", "posix", "nt"})
_MODULES = frozenset(
    {"site", "sitecustomize", "usercustomize", "runpy", "importlib", "imp", "_imp", "zipimport"}
    | {"pkgutil", "_frozen_importlib", "_frozen_importlib_external", "builtins"}
    | {"subprocess", "pty", "multiprocessing", "_posixsubprocess"}
)  # fmt: skip
_NAMES = frozenset(
    {"exec", "eval", "compile", "__import__", "__builtins__", "addsitedir", "pytest_plugins"}
    | {"__path__", "submodule_search_locations", "run_process", "open_process"}
    | {"discover", "TestProgram", "create_subprocess_exec", "create_subprocess_shell"}
)  # fmt: skip
_ATTRS = frozenset(
    {"addsitedir", "import_module", "putenv", "unsetenv", "environb", "spec_from_file_location"}
    | {"module_from_spec", "exec_module", "load_module", "load_source", "resolve_name", "sys"}
    | {"pytest_plugins", "__path__", "submodule_search_locations", "run_process", "open_process"}
    | {"discover", "TestProgram", "create_subprocess_exec", "create_subprocess_shell"}
)  # fmt: skip
_ENTRIES = frozenset({"main", "console_main", "TestProgram"})  # of unittest and pytest
_OS_SYS = frozenset({"sys", "os", "posix", "nt"})
# names a target-repo module may hand out (``from app import config``): the one honest narrowing
_HONEST_FROM_REPO = frozenset({"config", "types", "mock", "util", "inspect"})
_ENV_READS = frozenset({"get", "copy", "keys", "items", "values"})
_ENV_FROM = frozenset({"*", "environ", "environb", "putenv", "unsetenv", "sys"})
_OS_RUN = frozenset({"system", "popen", "startfile"})
_OS_RUN_PREFIXES = ("exec", "spawn", "posix_spawn")
_TEXT = ("pythonpath", ".pth", "sys.path", "sys.modules", "meta_path", "path_hooks")
_SCOPES = (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)


def writes_import_path(data: bytes) -> bool:
    """Whether ``data`` may write the import path (see the module docstring)."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # invalid escapes and the like are no answer
            tree = ast.parse(data)
        return _scan(tree)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return scan_sys_path_blob(data) is not False  # unreadable: the word search, as before


@dataclass
class _Ctx:
    """What one file's walk needs besides the node: the sys and os names it binds, the loads that
    are reads, the docstrings, and the strings that are operands of a comparison."""

    sys_names: set[str]
    os_names: set[str]
    safe: set[int]
    docs: set[int]
    compared: set[int]


def _runs_a_runner(nodes: list[ast.AST]) -> bool:
    """unittest's or pytest's entry points other than a direct unittest call with a string module
    (``sys_path_runners``), also on a longer chain (``_pytest.config.main``)."""
    runners = Runners()
    for node in nodes:
        runners.note(node)
    if runners.run_in_process(nodes):
        return True
    return any(
        isinstance(n, ast.Attribute)
        and n.attr in _ENTRIES
        and isinstance(n.value, ast.Attribute)
        and _root(n) in runners.roots
        for n in nodes
    )


def _root(node: ast.AST) -> str:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _from_repo(module: str | None, level: int) -> bool:
    """Whether a ``from`` import names a module of the target repository: relative, or not one
    of the standard library's."""
    return bool(level) or (module or "").partition(".")[0] not in sys.stdlib_module_names


def _held_if_imported(node: ast.Attribute, bound: dict[str, str]) -> bool:
    """``logging.config``, ``unittest.mock``: a HELD_IF_IMPORTED name on a chain that starts at an
    imported module, except a repository module's ``config``, ``types``, ``mock``, ``util``,
    ``inspect``."""
    if node.attr.lstrip("_") not in HELD_IF_IMPORTED or _root(node) not in bound:
        return False
    stdlib = bound[_root(node)] in sys.stdlib_module_names
    return stdlib or node.attr not in _HONEST_FROM_REPO


def _bound(nodes: list[ast.AST]) -> dict[str, str]:
    """Name an ``import`` binds -> the top-level module it names."""
    found: dict[str, str] = {}
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.partition(".")[0]
                found[alias.asname or top] = top
    return found


def _scan(tree: ast.AST) -> bool:
    nodes = list(ast.walk(tree))
    bound = _bound(nodes)
    if _runs_a_runner(nodes) or any(
        isinstance(n, ast.Attribute) and _held_if_imported(n, bound) for n in nodes
    ):
        return True
    sys_names, os_names = {"sys"}, set(_OS)
    for node in nodes:
        if isinstance(node, ast.Import) and _imports(node, sys_names, os_names):
            return True
        if isinstance(node, ast.ImportFrom) and _imports_from(node):
            return True
    ctx = _Ctx(sys_names, os_names, _safe_ids(nodes, sys_names, os_names), _docstrings(nodes),
               _compared(nodes))  # fmt: skip
    return any(_signal(n, ctx) for n in nodes)


def _compared(nodes: list[ast.AST]) -> set[int]:
    """Ids of the constants that are an operand of a comparison, or an item of a tuple, list or
    set operand (``os.name in ("posix", "java")``)."""
    found: set[int] = set()
    for node in nodes:
        if isinstance(node, ast.Compare):
            for operand in [node.left, *node.comparators]:
                found.add(id(operand))
                if isinstance(operand, (ast.Tuple, ast.List, ast.Set)):
                    found.update(id(item) for item in operand.elts)
    return found


def _docstrings(nodes: list[ast.AST]) -> set[int]:
    """Ids of the constants that are a module, class or function docstring."""
    found: set[int] = set()
    for node in nodes:
        if isinstance(node, _SCOPES) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _imports(node: ast.Import, sys_names: set[str], os_names: set[str]) -> bool:
    """Record the names ``import`` binds to sys and os; True when it imports a path module."""
    for alias in node.names:
        if alias.name == "sys" and alias.asname:
            sys_names.add(alias.asname)
        elif alias.name in _OS and alias.asname:
            os_names.add(alias.asname)
        if _import_module(alias.name):
            return True
    return False


def _import_module(dotted: str) -> bool:
    """Whether ``dotted`` is, or lies under, a module that changes the import path or the import
    system, runs a script or code, or starts a program (``IMPORT_MODULES``)."""
    if dotted.partition(".")[0] in _MODULES:
        return True
    return any(dotted == m or dotted.startswith(m + ".") for m in IMPORT_MODULES)


def _star_without_all(module: str) -> bool:
    """Whether ``from module import *`` binds names this scan cannot list: a standard-library
    module that does not define ``__all__`` (an extension module, or one we cannot read)."""
    if module.partition(".")[0] not in sys.stdlib_module_names:
        return False
    try:
        spec = importlib.util.find_spec(module)
        origin = spec.origin if spec else None
        if not origin or not origin.endswith(".py"):
            return True
        body = ast.parse(Path(origin).read_bytes()).body
    except (ImportError, ValueError, OSError, SyntaxError, MemoryError, RecursionError):
        return True
    return not any("__all__" in _assigned(n) for n in body)


def _assigned(node: ast.stmt) -> set[str]:
    """Names a top-level statement assigns."""
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    else:
        return set()
    return {t.id for t in targets if isinstance(t, ast.Name)}


def _held(name: str) -> bool:
    """Whether ``name`` is one ``sys_path_names.HELD`` lists, leading underscores aside: another
    module may hold sys, os or an import-system module under it (``logging.os``, ``random._os``)."""
    return name.lstrip("_") in HELD


def _imports_from(node: ast.ImportFrom) -> bool:
    names = [alias.name for alias in node.names]
    if any(_held(name) or name in DYNAMIC_NAMES | DYNAMIC_ATTRS for name in names):
        return True  # ``from random import _os as o``, ``from logging import sys as s``
    if any(_held_name_from(node, name) for name in names):
        return True  # ``from tools import sh``, ``from unittest import mock``
    if node.level == 0 and "*" in names and _star_without_all(node.module or ""):
        return True
    if node.level == 0 and any(_import_module(f"{node.module}.{name}") for name in names):
        return True
    if node.level == 0 and node.module == "sys":
        return any(name not in SAFE_SYS for name in names)
    if node.level == 0 and node.module in _OS:
        return any(name in _ENV_FROM or _starts_programs(name) for name in names)
    if node.level == 0 and _import_module(node.module or ""):
        return True
    # ``from logging import sys``, ``from anyio import run_process``
    return any(name in _MODULES or name in _ATTRS or name in _NAMES for name in names)


def _held_name_from(node: ast.ImportFrom, name: str) -> bool:
    """A HELD_IF_IMPORTED name taken by ``from`` import, except a repository module's ``config``,
    ``types``, ``mock``, ``util``, ``inspect``."""
    if name.lstrip("_") not in HELD_IF_IMPORTED:
        return False
    return not (name in _HONEST_FROM_REPO and _from_repo(node.module, node.level))


def _named(node: ast.AST, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def _starts_programs(name: str) -> bool:
    return name in _OS_RUN or name.startswith(_OS_RUN_PREFIXES)


def _environ(node: ast.AST, os_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Attribute) and node.attr == "environ" and _named(node.value, os_names)
    )


def _safe_ids(nodes: list[ast.AST], sys_names: set[str], os_names: set[str]) -> set[int]:
    """Ids of the nodes whose use is a read: ``sys.<SAFE_SYS>``, ``os.environ[k]`` as a load, in
    ``in`` tests, ``os.environ.get`` and friends, and ``dict(os.environ)``."""
    safe: set[int] = set()
    for node in nodes:
        if isinstance(node, ast.Attribute):
            if _named(node.value, sys_names) and node.attr in SAFE_SYS:
                safe.add(id(node.value))
            if _named(node.value, os_names):  # ``os.path``: only a bare ``os`` is a value
                safe.add(id(node.value))
            if node.attr in _ENV_READS and _environ(node.value, os_names):
                safe.add(id(node.value))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            if _environ(node.value, os_names):
                safe.add(id(node.value))
        elif isinstance(node, ast.Compare) and all(
            isinstance(op, (ast.In, ast.NotIn)) for op in node.ops
        ):
            safe.update(id(c) for c in node.comparators if _environ(c, os_names))
        elif isinstance(node, ast.Call) and _named(node.func, {"dict"}):
            safe.update(id(a) for a in node.args if _environ(a, os_names))
    return safe


def _signal(node: ast.AST, ctx: _Ctx) -> bool:
    if isinstance(node, ast.Name):
        if node.id in _NAMES or "syspath" in node.id.casefold():
            return True
        if node.id.lstrip("_") in HELD - _OS_SYS:
            return True  # a launcher or import-system module bound without an ``import``
        return node.id in ctx.sys_names | ctx.os_names and id(node) not in ctx.safe
    if isinstance(node, ast.Attribute):
        if node.attr in _ATTRS or _held(node.attr) or "syspath" in node.attr.casefold():
            return True
        if _named(node.value, ctx.os_names) and _starts_programs(node.attr):
            return True
        return _environ(node, ctx.os_names) and id(node) not in ctx.safe
    if isinstance(node, ast.keyword):
        return node.arg == "top_level_dir"
    if isinstance(node, ast.MatchClass):
        return any(_held(a) or a in DYNAMIC_ATTRS or _starts_programs(a) for a in node.kwd_attrs)
    if isinstance(node, ast.Constant) and id(node) not in ctx.docs:
        return _text_signal(node.value, id(node) not in ctx.compared)
    return False


def _text_signal(value: object, name_counts: bool) -> bool:
    """A string that names the import path, ``discover``, or (outside a comparison) a held name
    (``getattr(x, "os")``, ``vars(x)["_os"]``, ``attrgetter("subprocess")``)."""
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    if not isinstance(value, str):
        return False
    text = value.casefold()
    if text == "discover" or any(word in text for word in _TEXT):
        return True
    return name_counts and value.lstrip("_") in HELD

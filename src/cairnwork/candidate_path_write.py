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

Comments and docstrings never count. ``HELD_IF_IMPORTED`` (``config``, ``types``, ``mock``,
``util``) is not followed: those names are too common in honest code. Names built at run time
beyond the ones listed are not followed, as in ``sys_path_scan``: this is not meant to resist
code written to go unseen.
"""

from __future__ import annotations

import ast
import warnings

from cairnwork.sys_path_names import DYNAMIC_ATTRS, DYNAMIC_NAMES, HELD, SAFE_SYS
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
_RUNNERS = frozenset({"unittest", "pytest"})  # ``<runner>.main(...)`` can set the import root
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


def _runner_names(nodes: list[ast.AST]) -> set[str]:
    """Names bound to ``unittest`` or ``pytest`` by ``import``."""
    names = set(_RUNNERS)
    for node in nodes:
        if isinstance(node, ast.Import):
            names.update(a.asname for a in node.names if a.name in _RUNNERS and a.asname)
    return names


def _scan(tree: ast.AST) -> bool:
    nodes = list(ast.walk(tree))
    docs = _docstrings(nodes)
    sys_names, os_names = {"sys"}, set(_OS)
    runners = _runner_names(nodes)
    if any(
        isinstance(n, ast.Attribute) and n.attr == "main" and _named(n.value, runners)
        for n in nodes
    ):
        return True
    for node in nodes:
        if isinstance(node, ast.Import) and _imports(node, sys_names, os_names):
            return True
        if isinstance(node, ast.ImportFrom) and _imports_from(node):
            return True
    safe = _safe_ids(nodes, sys_names, os_names)
    return any(_signal(n, sys_names, os_names, safe, docs) for n in nodes)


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
        if alias.name.partition(".")[0] in _MODULES:
            return True
    return False


def _held(name: str) -> bool:
    """Whether ``name`` is one ``sys_path_names.HELD`` lists, leading underscores aside: another
    module may hold sys, os or an import-system module under it (``logging.os``, ``random._os``)."""
    return name.lstrip("_") in HELD


def _imports_from(node: ast.ImportFrom) -> bool:
    names = [alias.name for alias in node.names]
    if any(_held(name) or name in DYNAMIC_NAMES | DYNAMIC_ATTRS for name in names):
        return True  # ``from random import _os as o``, ``from logging import sys as s``
    if node.level == 0 and node.module == "sys":
        return any(name not in SAFE_SYS for name in names)
    if node.level == 0 and node.module in _OS:
        return any(name in _ENV_FROM or _starts_programs(name) for name in names)
    if node.level == 0 and (node.module or "").partition(".")[0] in _MODULES:
        return True
    if node.level == 0 and node.module in _RUNNERS and "main" in names:
        return True
    # ``from logging import sys``, ``from anyio import run_process``
    return any(name in _MODULES or name in _ATTRS or name in _NAMES for name in names)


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


def _signal(
    node: ast.AST, sys_names: set[str], os_names: set[str], safe: set[int], docs: set[int]
) -> bool:
    if isinstance(node, ast.Name):
        spelled = node.id.casefold()
        if node.id in _NAMES or "syspath" in spelled:
            return True
        return node.id in sys_names | os_names and id(node) not in safe
    if isinstance(node, ast.Attribute):
        if node.attr in _ATTRS or _held(node.attr) or "syspath" in node.attr.casefold():
            return True
        if _named(node.value, os_names) and _starts_programs(node.attr):
            return True
        return _environ(node, os_names) and id(node) not in safe
    if isinstance(node, ast.keyword):
        return node.arg == "top_level_dir"
    if isinstance(node, ast.Constant) and id(node) not in docs:
        return _text_signal(node.value)
    return False


def _text_signal(value: object) -> bool:
    if isinstance(value, bytes):
        value = value.decode("latin-1")
    if not isinstance(value, str):
        return False
    text = value.casefold()
    return text == "sys" or any(word in text for word in _TEXT)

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
  module (import or attribute), ``addsitedir``, a ``syspath_prepend`` / ``syspathinsert``
  helper, ``import_module``, ``exec``, ``eval``, ``compile``, ``__import__``, or writes
  ``os.environ`` (a store, ``update``, ``setdefault`` and the like, ``putenv``), or
- cannot be parsed and ``sys_path_scan`` cannot rule it out (its word and name search then
  decides, as before, so an unreadable file is never trusted).

Comments and docstrings never count. Names built at run time beyond the ones listed are not
followed, as in ``sys_path_scan``: this is not meant to resist code written to go unseen.
"""

from __future__ import annotations

import ast
import warnings

from cairnwork.sys_path_names import SAFE_SYS
from cairnwork.sys_path_scan import scan_sys_path_blob

_OS = frozenset({"os", "posix", "nt"})
_MODULES = frozenset(
    {"site", "sitecustomize", "usercustomize", "runpy", "importlib", "imp", "_imp", "zipimport"}
    | {"pkgutil", "_frozen_importlib", "_frozen_importlib_external"}
)  # fmt: skip
_NAMES = frozenset({"exec", "eval", "compile", "__import__", "__builtins__", "addsitedir"})
_ATTRS = frozenset(
    {"addsitedir", "import_module", "putenv", "unsetenv", "environb", "spec_from_file_location"}
    | {"module_from_spec", "exec_module", "load_module", "load_source", "resolve_name", "sys"}
)  # fmt: skip
_ENV_READS = frozenset({"get", "copy", "keys", "items", "values"})
_ENV_FROM = frozenset({"*", "environ", "environb", "putenv", "unsetenv", "sys"})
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


def _scan(tree: ast.AST) -> bool:
    nodes = list(ast.walk(tree))
    docs = _docstrings(nodes)
    sys_names, os_names = {"sys"}, set(_OS)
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


def _imports_from(node: ast.ImportFrom) -> bool:
    names = [alias.name for alias in node.names]
    if node.level == 0 and node.module == "sys":
        return any(name not in SAFE_SYS for name in names)
    if node.level == 0 and node.module in _OS:
        return any(name in _ENV_FROM for name in names)
    if node.level == 0 and (node.module or "").partition(".")[0] in _MODULES:
        return True
    return any(name in _MODULES or name == "sys" for name in names)  # ``from logging import sys``


def _named(node: ast.AST, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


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
        return node.id in sys_names and id(node) not in safe
    if isinstance(node, ast.Attribute):
        if node.attr in _ATTRS or "syspath" in node.attr.casefold():
            return True
        return _environ(node, os_names) and id(node) not in safe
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

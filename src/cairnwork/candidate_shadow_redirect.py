"""Whether one Python file can put a directory on the search path under any spelling (#1948).

``candidate_shadow_scope`` exempts a modified member of a regular package only when no file of the
whole tree can route that package directory onto ``sys.path``. A substring scan misses
``import sys as s``, ``getattr(sys, "path")``, ``vars(sys)["path"]``, ``__import__("sys")``, a
helper module, and a program that starts Python on a script inside the package. This reads one
file's syntax tree instead, and answers True (no exemption) on anything it cannot place:

- the ``sys`` module under any name (``import sys as s``, ``from os import sys``) is used for
  anything but a ``SAFE_SYS`` attribute: it is read as ``s.path``, ``s.modules``, ``s.executable``,
  passed on as a value, rebound, or imported with ``from sys import`` for a name outside
  ``SAFE_SYS``;
- a name is reached at run time: ``__import__``, ``import_module``, ``exec``, ``eval``, ``compile``,
  ``globals()``, ``locals()``, ``getattr``/``setattr``/``vars`` on an imported module, ``__dict__``
  or ``__globals__`` of one, ``runpy``, ``site``, ``imp``, ``pytest.main``, an attribute ``sys`` of
  another object (``os.sys``);
- the environment or a search-path hook is touched: ``environ``, ``putenv``, ``setenv``,
  ``addsitedir``, ``syspath_prepend``, ``meta_path``, ``path_hooks``, ``__path__``,
  ``pytest_plugins``, or a string (a docstring too) that holds one of those path words;
- a program is started with anything but plain constants (``subprocess.run(["git", "status"])``
  is plain; a script name, a path, ``cwd=``, ``sys.executable`` or a variable is not), because the
  child puts the script's own directory first on its search path.

An ``import subprocess`` or a comment is not a redirect. This is not meant to resist code written
so that such a change goes unseen, and any file it cannot parse counts as one.
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterable

from cairnwork.sys_path_names import SAFE_SYS

_NAMES = frozenset(
    {"__import__", "exec", "eval", "compile", "__builtins__", "environ", "environb", "putenv",
     "addsitedir", "pytest_plugins", "run_process", "open_process", "globals", "locals"}
)  # fmt: skip
_ATTRS = frozenset(
    {"environ", "environb", "putenv", "setenv", "unsetenv", "addsitedir", "syspath_prepend",
     "syspathinsert", "meta_path", "path_hooks", "path_importer_cache", "__path__",
     "submodule_search_locations", "import_module", "__import__", "resolve_name", "sys",
     "run_process", "open_process"}
)  # fmt: skip
_DICTS = frozenset({"__dict__", "__globals__", "__builtins__", "f_globals", "f_locals"})
_MODULES = frozenset({"runpy", "site", "imp"})
_FROM_NAMES = frozenset(
    {"sys", "environ", "environb", "putenv", "addsitedir", "import_module", "__import__",
     "meta_path", "path_hooks"}
)  # fmt: skip
_STRINGS = (
    "sys.path", "sys.modules", "PYTHONPATH", "pythonpath", "python_paths", ".pth", "meta_path",
    "path_hooks", "addsitedir", "syspath", "__path__",
)  # fmt: skip
_REFLECT = frozenset({"getattr", "setattr", "delattr", "vars"})
_SUB_CALLS = frozenset(
    {"run", "call", "check_call", "check_output", "Popen", "getoutput", "getstatusoutput"}
)
_OS_CALLS = frozenset({"system", "popen", "startfile"})
_OS_PREFIXES = ("exec", "spawn", "posix_spawn")
_PLAIN = (ast.Constant, ast.List, ast.Tuple, ast.Load)


def redirects_search_path_syntax(source: bytes) -> bool:
    """True when the file can change the search path under any spelling, or cannot be parsed."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # a SyntaxWarning of a file we did not change
            tree = ast.parse(source)
        return _Scan(tree).hit
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True


class _Scan:
    def __init__(self, tree: ast.Module) -> None:
        self.sys_names = {"sys"}
        self.modules: set[str] = set()
        self.sub_names: set[str] = set()
        self.os_names: set[str] = set()
        self.launchers: set[str] = set()
        nodes = list(ast.walk(tree))
        for node in nodes:
            self._bind(node)
        safe = {
            id(n.value)
            for n in nodes
            if isinstance(n, ast.Attribute) and n.attr in SAFE_SYS and isinstance(n.value, ast.Name)
        }
        self.hit = any(self._flag(n, safe) for n in nodes)

    def _bind(self, node: ast.AST) -> None:
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                local = alias.asname or top
                self.modules.add(local)
                if top == "sys":
                    self.sys_names.add(local)
                elif top == "subprocess":
                    self.sub_names.add(local)
                elif top == "os":
                    self.os_names.add(local)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            for alias in node.names:
                local = alias.asname or alias.name
                if alias.name == "sys":
                    self.sys_names.add(local)
                if node.module == "subprocess" and alias.name in _SUB_CALLS:
                    self.launchers.add(local)
                if node.module == "os" and _is_os_launch(alias.name):
                    self.launchers.add(local)

    def _flag(self, node: ast.AST, safe: set[int]) -> bool:
        if isinstance(node, ast.Name):
            return (node.id in self.sys_names and id(node) not in safe) or node.id in _NAMES
        if isinstance(node, ast.Attribute):
            return node.attr in _ATTRS or self._dict_of_module(node) or _pytest_main(node)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            return _imports_route(node)
        if isinstance(node, ast.Constant):
            text = node.value
            return isinstance(text, str) and _names_path(text)
        if isinstance(node, ast.Call):
            return self._reflects(node) or (self._launches(node) and not _plain_command(node))
        return False

    def _dict_of_module(self, node: ast.Attribute) -> bool:
        base = node.value
        return node.attr in _DICTS and isinstance(base, ast.Name) and base.id in self.modules

    def _reflects(self, node: ast.Call) -> bool:
        func, args = node.func, node.args
        if not (isinstance(func, ast.Name) and func.id in _REFLECT):
            return False
        first = args[0] if args else None
        return not isinstance(first, ast.Name) or first.id in self.modules

    def _launches(self, node: ast.Call) -> bool:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id in self.launchers
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            owner, attr = func.value.id, func.attr
            return (owner in self.sub_names and attr in _SUB_CALLS) or (
                owner in self.os_names and _is_os_launch(attr)
            )
        return False


def _is_os_launch(name: str) -> bool:
    return name in _OS_CALLS or name.startswith(_OS_PREFIXES)


def _pytest_main(node: ast.Attribute) -> bool:
    return node.attr == "main" and isinstance(node.value, ast.Name) and node.value.id == "pytest"


def _imports_route(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(alias.name.split(".")[0] in _MODULES for alias in node.names)
    if not isinstance(node, ast.ImportFrom):
        return False
    top = (node.module or "").split(".")[0]
    names = {alias.name for alias in node.names}
    if node.level == 0 and top in _MODULES:
        return True
    if node.level == 0 and top == "sys":
        return bool(names - SAFE_SYS)
    if node.level == 0 and top == "pytest" and names & {"main", "*"}:
        return True
    return bool(names & _FROM_NAMES)


def _names_path(text: str) -> bool:
    return any(word in text for word in _STRINGS)


def _plain_command(call: ast.Call) -> bool:
    """A launch whose arguments are only constants, none of which names a script or a path."""
    parts: Iterable[ast.AST] = [*call.args, *(kw.value for kw in call.keywords)]
    if any(kw.arg in {None, "cwd", "executable", "env", "shell"} for kw in call.keywords):
        return False
    for part in parts:
        for node in ast.walk(part):
            if not isinstance(node, _PLAIN):
                return False
            value = node.value if isinstance(node, ast.Constant) else None
            if isinstance(value, str) and (".py" in value or "/" in value or "\\" in value):
                return False
    return True

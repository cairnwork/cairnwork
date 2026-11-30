"""The allow list behind the exemption of a package member (#1948, integration owner's ruling).

``candidate_shadow_redirect`` is a list of spellings that change the search path. Three rounds of
review each found the next spelling. This module inverts it: a tree file keeps the exemption only
when everything it does is on a short list, and anything else is not exempt (main's behaviour).

A file passes only when all of these hold:

- every import is of an allowed module (``ALLOWED``), of a module or package of the tree itself
  (``local``), or relative; no alias (``import sys as s``), no star import, and from
  ``sys``/``subprocess``/``pytest`` only the names listed below;
- an imported module is only ever used as ``module.attribute``, never as a value, so it cannot be
  held in a variable, handed on, or rebound; of ``sys``, ``subprocess`` and ``pytest`` only the
  listed attributes are read, and no dunder attribute (``__globals__``, ``__self__``, ``__dict__``)
  and none of ``getattr``/``vars``/``exec``/``eval``/``compile``/``globals``/``locals``;
- a program is started only as ``subprocess.<launcher>([constants...])`` with ``git``, or with
  Python for ``--version`` or for ``-m pytest`` followed by listed options. Starting Python on
  anything else (a script, a directory, ``-c``, another ``-m``) changes the child's search path
  and is not on the list, whatever its spelling: a variable, ``sys.executable``, a shell string,
  ``cwd=`` or an environment is not a list of constants either.

The older scan in ``candidate_shadow_redirect`` still runs too, so this only tightens.
"""

from __future__ import annotations

import ast
import re
import warnings

from cairnwork.sys_path_names import SAFE_SYS

ALLOWED = frozenset({"__future__", "sys", "subprocess", "pytest", "types", "typing", "dataclasses"})
_PYTEST = frozenset(
    {"fixture", "mark", "raises", "fail", "skip", "param", "approx", "warns", "xfail"}
)
_LAUNCH = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_SUBPROCESS = _LAUNCH | {"PIPE", "DEVNULL", "STDOUT", "CalledProcessError", "TimeoutExpired"}
_SYS_CHAIN = frozenset({"version_info", "platform", "version", "maxsize", "byteorder", "argv"})
_KEYWORDS = frozenset(
    {"check", "capture_output", "text", "timeout", "encoding", "stdout", "stderr"}
)
_OPTIONS = frozenset(
    {"-q", "-qq", "-v", "-vv", "-x", "-s", "-l", "--lf", "--ff", "--nf", "--sw", "--collect-only",
     "--tb=short", "--tb=no", "--tb=line", "--no-header", "-ra", "-rA", "-rf"}
)  # fmt: skip
_DUNDER_OK = frozenset({"__name__", "__file__", "__doc__", "__version__", "__init__", "__all__"})
_DYNAMIC = frozenset(
    {"getattr", "setattr", "delattr", "vars", "globals", "locals", "exec", "eval", "compile",
     "breakpoint"}
)  # fmt: skip
_PATH_WORDS = ("pythonpath", "syspath", "meta_path", "path_hooks", "addsitedir", "inicfg")
_PYTHON = re.compile(r"python[0-9.]*")


def local_names(paths: list[str]) -> frozenset[str]:
    """Every directory name and module stem of the tree: what ``import <name>`` can mean there."""
    names: set[str] = set()
    for path in paths:
        *dirs, leaf = path.split("/")
        names.update(dirs)
        if leaf.endswith(".py"):
            names.add(leaf[:-3])
    return frozenset(names)


def outside_allow_list(source: bytes, local: frozenset[str]) -> bool:
    """True when the file does anything off the list, or cannot be parsed."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
        return _Check(tree, local).hit
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True


class _Check:
    def __init__(self, tree: ast.Module, local: frozenset[str]) -> None:
        self.ok_modules = ALLOWED | local
        self.modules: set[str] = set()
        self.launchers: set[str] = set()
        nodes = list(ast.walk(tree))
        self.bad_import = any(self._import(n) for n in nodes)
        self.bases = {
            id(n.value)
            for n in nodes
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)
        }
        self.callee = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
        self.chained = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
        self.hit = self.bad_import or any(self._flag(n) for n in nodes)

    def _import(self, node: ast.AST) -> bool:
        """True for an import off the list; records the module names it binds."""
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split(".")[0]
                if top not in self.ok_modules or alias.asname not in {None, alias.name}:
                    return True
                self.modules.add(top)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            top = (node.module or "").split(".")[0]
            names = {alias.name for alias in node.names}
            if top not in self.ok_modules or any(
                a.asname not in {None, a.name} for a in node.names
            ):
                return True
            allowed = {"sys": SAFE_SYS, "subprocess": _SUBPROCESS, "pytest": _PYTEST}.get(top)
            if "*" in names or (allowed is not None and not names <= allowed):
                return True
            if top == "subprocess":
                self.launchers |= names & _LAUNCH
        return False

    def _flag(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return self._name(node)
        if isinstance(node, ast.Attribute):
            return self._attribute(node)
        if isinstance(node, ast.Call):
            return self._launch(node) and not _listed_command(node)
        return False

    def _name(self, node: ast.Name) -> bool:
        if node.id in _DYNAMIC or _odd_dunder(node.id) or _path_word(node.id):
            return True
        if node.id in self.modules:
            return id(node) not in self.bases  # only ever the base of ``name.attribute``
        return node.id in self.launchers and id(node) not in self.callee

    def _attribute(self, node: ast.Attribute) -> bool:
        if _odd_dunder(node.attr) or _path_word(node.attr):
            return True
        owner = node.value
        if not (isinstance(owner, ast.Name) and owner.id in self.modules):
            return False
        if owner.id == "sys":
            return node.attr not in SAFE_SYS or (
                id(node) in self.chained and node.attr not in _SYS_CHAIN
            )
        if owner.id == "pytest":
            return node.attr not in _PYTEST
        if owner.id == "subprocess":
            return node.attr not in _SUBPROCESS or (
                node.attr in _LAUNCH and id(node) not in self.callee
            )
        return False

    def _launch(self, node: ast.Call) -> bool:
        func = node.func
        if isinstance(func, ast.Name):
            return func.id in self.launchers
        owner = func.value if isinstance(func, ast.Attribute) else None
        return (
            isinstance(owner, ast.Name)
            and owner.id == "subprocess"
            and "subprocess" in self.modules
            and func.attr in _LAUNCH  # type: ignore[union-attr]
        )


def _odd_dunder(name: str) -> bool:
    return name.startswith("__") and name.endswith("__") and name not in _DUNDER_OK


def _path_word(name: str) -> bool:
    return any(word in name.lower() for word in _PATH_WORDS)


def _listed_command(call: ast.Call) -> bool:
    """``git ...``, ``python --version`` or ``python -m pytest <listed options>``, all constants."""
    if any(kw.arg not in _KEYWORDS or not _is_value(kw.value) for kw in call.keywords):
        return False
    if len(call.args) != 1 or not isinstance(call.args[0], (ast.List, ast.Tuple)):
        return False
    words: list[str] = []
    for elt in call.args[0].elts:
        if not (isinstance(elt, ast.Constant) and isinstance(elt.value, str)):
            return False
        words.append(elt.value)
    if not words:
        return False
    program, args = words[0], words[1:]
    if program == "git":
        return True
    if not _PYTHON.fullmatch(program):
        return False
    return args == ["--version"] or (args[:2] == ["-m", "pytest"] and set(args[2:]) <= _OPTIONS)


def _is_value(node: ast.AST) -> bool:
    """A keyword value that is a constant or ``subprocess.PIPE`` and the like."""
    return isinstance(node, ast.Constant) or (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "subprocess"
        and node.attr in _SUBPROCESS - _LAUNCH
    )

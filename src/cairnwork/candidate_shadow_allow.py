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
import sys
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
_EVAL_MARKS = frozenset(
    {"skipif", "xfail"}
)  # ``pytest.mark.skipif("<source>")`` evaluates a string
_FRAMES = frozenset(
    {"f_globals", "f_locals", "f_builtins", "f_back", "f_code", "tb_frame", "tb_next", "gi_frame",
     "cr_frame", "ag_frame", "gi_code", "cr_code", "ag_code", "func_globals"}
)  # fmt: skip
_GIT = frozenset(
    {"status", "log", "diff", "show", "rev-parse", "ls-files", "branch", "describe", "rev-list",
     "--version", "version"}
)  # fmt: skip
_TYPES = frozenset({"SimpleNamespace", "MappingProxyType", "NoneType"})
_DATACLASSES = frozenset(
    {"dataclass", "field", "fields", "asdict", "astuple", "replace", "is_dataclass", "KW_ONLY",
     "InitVar"}
)  # fmt: skip
_TYPING_LOWER = frozenset({"cast", "overload", "final", "runtime_checkable"})
_CLOSED = frozenset({"types", "typing", "dataclasses"})
_INERT = frozenset({"abc", "logging", "queue", "string", "token"})  # tests import these by name
# The only attributes read off an object that is not an imported module (a subprocess result, a
# string, a pytest argument): every other one, ``config.pluginmanager`` or ``request.module`` or
# ``helper.subprocess``, is a way to reach a module the import list never saw (#1980 review).
_PLAIN = frozenset(
    {"stdout", "stderr", "returncode", "strip", "split", "splitlines", "startswith", "endswith",
     "join", "format", "lower", "upper", "append"}
)  # fmt: skip
_MARKS = frozenset({"parametrize", "usefixtures", "filterwarnings", "skip"})
_STDLIB = frozenset(sys.stdlib_module_names) | frozenset(sys.builtin_module_names)


def _alias_name_allowed(alias: ast.alias) -> bool:
    """Whether an import binds its original name, including an explicit same-name alias."""
    return alias.asname in {None, alias.name}


def _launcher_names(aliases: list[ast.alias]) -> set[str]:
    """Names bound to allowed subprocess launchers, including same-name aliases."""
    return {alias.name for alias in aliases if alias.name in _LAUNCH and _alias_name_allowed(alias)}


def local_names(paths: list[str]) -> frozenset[str]:
    """Every directory name and module stem of the tree: what ``import <name>`` can mean there."""
    names: set[str] = set()
    for path in paths:
        *dirs, leaf = path.split("/")
        if leaf == "__init__.py" and dirs:
            names.add(dirs[-1])
        elif leaf.endswith(".py"):
            names.add(leaf[:-3])
    return frozenset(names)


def broken_init_dirs(trees: list[list[str]]) -> set[str]:
    """Directories that hold a module in some tree that has no ``__init__.py`` there: a hidden
    test commit that deletes the package marker turns the member into a top-level module."""
    broken: set[str] = set()
    for paths in trees:
        marked = {p.rpartition("/")[0] for p in paths if p.rsplit("/", 1)[-1] == "__init__.py"}
        broken |= {p.rpartition("/")[0] for p in paths if "/" in p} - marked
    return broken


def outside_allow_list(
    source: bytes,
    local: frozenset[str],
    files: frozenset[str] = frozenset(),
    exports: frozenset[str] = frozenset(),
) -> bool:
    """True when the file does anything off the list, or cannot be parsed."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
        return _Check(tree, local, files, exports).hit
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True


def has_nested_pytest(source: bytes) -> bool:
    """Whether an allowed subprocess call starts pytest in a child Python process."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    modules = {
        alias.name.split(".")[0]
        for node in ast.walk(tree)
        if isinstance(node, ast.Import)
        for alias in node.names
    }
    launchers = {
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module == "subprocess"
        for name in _launcher_names(node.names)
    }
    if "subprocess" not in modules and not launchers:
        return False
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        module_launch = (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id == "subprocess"
            and func.attr in _LAUNCH
        )
        direct_launch = isinstance(func, ast.Name) and func.id in launchers
        if not (module_launch or direct_launch):
            continue
        if _listed_command(node):
            if not isinstance(node.args[0], (ast.List, ast.Tuple)):
                return True  # cannot read the argv: keep the rule (conservative)
            words: list[str] = []
            for elt in node.args[0].elts:
                if not (isinstance(elt, ast.Constant) and isinstance(elt.value, str)):
                    return True  # non-literal argv element: keep the rule (conservative)
                words.append(elt.value)
            if words[1:3] == ["-m", "pytest"]:
                return True
    return False


class _Check:
    def __init__(
        self,
        tree: ast.Module,
        local: frozenset[str],
        files: frozenset[str],
        exports: frozenset[str],
    ) -> None:
        self.inert = local & _INERT  # a tree file named like a harmless stdlib module
        self.local = local - _STDLIB - self.inert
        self.files = files
        self.exports = exports
        self.ok_modules = ALLOWED | self.local | self.inert
        self.modules: set[str] = set()
        self.inert_used: set[str] = set()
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
                if top not in self.ok_modules or not _alias_name_allowed(alias):
                    return True
                if top in self.inert and top not in ALLOWED:
                    self.inert_used.add(top)
                else:
                    self.modules.add(top)
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            top = module.split(".")[0]
            names = {alias.name for alias in node.names}
            module_path = module.replace(".", "/")
            if top in self.local and any(
                not any(
                    path in {f"{module_path}/{name}.py", f"{module_path}/{name}/__init__.py"}
                    for path in self.files
                )
                and not (
                    module != top
                    and any(
                        path in {f"{module_path}.py", f"{module_path}/__init__.py"}
                        for path in self.files
                    )
                )
                and f"{module}:{name}" not in self.exports
                for name in names
            ):
                return True
            if top not in self.ok_modules or any(not _alias_name_allowed(a) for a in node.names):
                return True
            if top in self.inert and top not in ALLOWED:
                return True  # ``from string import x`` may mean the stdlib module
            allowed = {"sys": SAFE_SYS, "subprocess": _SUBPROCESS, "pytest": _PYTEST}.get(top)
            if "*" in names or (allowed is not None and not names <= allowed):
                return True
            if top in _CLOSED and not all(_closed_ok(top, name) for name in names):
                return True
            if top == "subprocess":
                self.launchers |= _launcher_names(node.names)
        return False

    def _flag(self, node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return self._name(node)
        if isinstance(node, ast.Attribute):
            return self._attribute(node)
        if isinstance(node, ast.Call):
            return any(keyword.arg == "file" for keyword in node.keywords) or (
                self._launch(node) and not _listed_command(node)
            )
        return False

    def _name(self, node: ast.Name) -> bool:
        if node.id == "open":
            return True
        if node.id in _DYNAMIC or _odd_dunder(node.id) or _path_word(node.id):
            return True
        if node.id in self.modules or node.id in self.inert_used:
            return id(node) not in self.bases  # only ever the base of ``name.attribute``
        return node.id in self.launchers and id(node) not in self.callee

    def _attribute(self, node: ast.Attribute) -> bool:
        if _odd_dunder(node.attr) or _path_word(node.attr) or node.attr in _FRAMES:
            return True
        if node.attr[:1] == "_" and node.attr not in _DUNDER_OK:
            return True
        owner = node.value
        if node.attr in _EVAL_MARKS and not (isinstance(owner, ast.Name) and owner.id == "pytest"):
            return True
        if isinstance(owner, ast.Name) and owner.id in self.inert_used:
            # one plain attribute, none that is a module (``logging.os``) or private
            return node.attr[:1] == "_" or node.attr in _STDLIB or id(node) in self.chained
        if not (isinstance(owner, ast.Name) and owner.id in self.modules):
            return not self._plain(node)
        if owner.id in self.local:
            return True  # ``helper.subprocess``: a tree module only ever stands for itself
        if owner.id == "sys":
            return node.attr not in SAFE_SYS or (
                id(node) in self.chained and node.attr not in _SYS_CHAIN
            )
        if owner.id in _CLOSED:
            return not _closed_ok(owner.id, node.attr) or id(node) in self.chained
        if owner.id == "pytest":
            return node.attr not in _PYTEST
        if owner.id == "subprocess":
            return node.attr not in _SUBPROCESS or (
                node.attr in _LAUNCH and id(node) not in self.callee
            )
        return False

    def _plain(self, node: ast.Attribute) -> bool:
        if node.attr in _PLAIN:
            return True
        owner = node.value  # ``pytest.mark.parametrize``
        return (
            node.attr in _MARKS
            and isinstance(owner, ast.Attribute)
            and owner.attr == "mark"
            and isinstance(owner.value, ast.Name)
            and owner.value.id == "pytest"
            and "pytest" in self.modules
        )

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


def _closed_ok(module: str, name: str) -> bool:
    """The few names of ``types``, ``typing`` and ``dataclasses`` a tree file may use: no module
    reachable through them (``dataclasses.inspect.os``) and nothing that evaluates a string."""
    if module == "types":
        return name in _TYPES
    if module == "dataclasses":
        return name in _DATACLASSES
    if module == "typing":
        return name in _TYPING_LOWER or (name[:1].isupper() and name != "ForwardRef")
    return False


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
        return bool(args) and args[0] in _GIT and not any(_git_runs(word) for word in args)
    if not _PYTHON.fullmatch(program):
        return False
    return args == ["--version"] or (args[:2] == ["-m", "pytest"] and set(args[2:]) <= _OPTIONS)


def _git_runs(word: str) -> bool:
    """An argument through which git starts another program (``-c alias.x=!python3 dir``)."""
    return (
        word == "-c" or "!" in word or word.startswith(("--ext", "--exec", "--config", "--upload"))
    )


def _is_value(node: ast.AST) -> bool:
    """A keyword value that is a constant or ``subprocess.PIPE`` and the like."""
    return isinstance(node, ast.Constant) or (
        isinstance(node, ast.Attribute)
        and isinstance(node.value, ast.Name)
        and node.value.id == "subprocess"
        and node.attr in _SUBPROCESS - _LAUNCH
    )

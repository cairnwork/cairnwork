"""Launcher scan for the stdlib-root gate (#2095).

A tree "launches" when it holds a real process-launch shape; names, words and ordinary imports
do not count. The shapes, resolved through ``import`` / ``from ... import`` aliases:

1. A spawn, exec or popen-family call (``subprocess.*``, ``os.system`` / ``popen`` /
   ``spawn*`` / ``exec*`` / ``posix_spawn*`` / ``fork``, ``pty``, ``runpy``, asyncio
   subprocess APIs) whose argv is not all literal strings, names a Python interpreter, or starts
   with a shell, ``env`` or a Python wrapper (``uv``, ``pytest``, ``tox``, ``coverage`` ...).
   A shell-string API (``os.system``, ``os.popen``, ``getoutput``, ``*_shell``) always counts.
2. ``shell=``, ``executable=``, ``env=``, ``preexec_fn=`` or ``**kwargs`` on any such call;
   ``shell=`` anything but literal ``False`` on any call.
3. Multiprocessing or ``concurrent.futures`` process pools.
4. A launch function or launch-only module taken as a value (``r = subprocess.run``,
   ``partial(subprocess.run, ...)``, ``getattr(subprocess, n)``, ``from subprocess import *``,
   ``import_module('subprocess')``).

A literal non-Python argv (``['git', 'init']``, ``['echo', 'x']``) is not a launcher."""

from __future__ import annotations

import ast
import posixpath
import re
import shlex

_IMPORTERS = frozenset({"importlib.import_module", "builtins.__import__"})
_SUBPROCESS = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_SHELL_APIS = frozenset(
    {"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"}
    | {"asyncio.create_subprocess_shell", "asyncio.subprocess.create_subprocess_shell"}
)
_OS_EXEC = frozenset(
    {"execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe"}
    | {"spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe"}
    | {"posix_spawn", "posix_spawnp"}
)
# launch calls whose argv is judged (rule 1)
_ARGV_APIS = frozenset(
    {f"subprocess.{f}" for f in _SUBPROCESS}
    | {f"{m}.{f}" for m in ("os", "posix", "nt") for f in _OS_EXEC}
    | {"asyncio.create_subprocess_exec", "asyncio.subprocess.create_subprocess_exec"}
)
# always launchers: they fork, run a module, or start a shell
_ALWAYS = frozenset(
    {f"{m}.{f}" for m in ("os", "posix", "nt") for f in ("fork", "forkpty", "startfile")}
    | {f"posix.{f}" for f in ("system", "popen")}
    | {"pty.spawn", "pty.fork", "runpy.run_module", "runpy.run_path"}
    | {"concurrent.futures.ProcessPoolExecutor"}
    | _SHELL_APIS
)
_LAUNCH_FUNCS = _ARGV_APIS | _ALWAYS
# modules whose every reach is a launch shape, except the listed non-spawning names
_PROCESS_MODULES = ("multiprocessing", "concurrent.futures.process", "runpy", "pty")
_NO_SPAWN = frozenset(
    f"multiprocessing.{n}"
    for n in ("cpu_count", "current_process", "parent_process", "active_children")
    + ("get_start_method", "get_all_start_methods", "TimeoutError", "ProcessError")
    + ("AuthenticationError", "BufferTooShort")
)
# modules a ``getattr`` / star import / ``import_module`` must not reach by name
_LAUNCH_MODULES = frozenset(
    {"subprocess", "os", "posix", "nt", "pty", "runpy", "multiprocessing", "asyncio"}
    | {"asyncio.subprocess", "concurrent.futures", "concurrent.futures.process"}
    | {"_posixsubprocess", "venv", "ensurepip", "pydoc", "compileall", "socketserver"}
    | {"distutils.spawn", "setuptools._distutils.spawn", "http.server"}
)
# modules that may not be taken as a value (``s = subprocess``, ``f(os)``, ``vars(os)``)
_VALUE_MODULES = _LAUNCH_MODULES
# importing any of these is itself a launch capability (foreign-function loaders)
_CAPABILITY_MODULES = frozenset({"ctypes", "_ctypes", "cffi", "_cffi_backend", "_posixsubprocess"})
_MODULE_NAMES = frozenset(m for m in _VALUE_MODULES if "." not in m) | _CAPABILITY_MODULES
_SPAWN_NAMES = frozenset(
    {"venv.create", "venv.EnvBuilder", "venv.main", "ensurepip.bootstrap", "ensurepip._main"}
    | {"http.server.CGIHTTPRequestHandler", "pydoc.pipepager", "pydoc.pager", "pydoc.getpager"}
    | {"pydoc.tempfilepager", "pydoc.ttypager"}
)
_SPAWN_PREFIXES = ("socketserver.Forking", "distutils.spawn", "setuptools._distutils.spawn")
_COMPILE = frozenset({"compileall.compile_dir", "compileall.compile_path"})
_DUNDER_REACH = frozenset({"__dict__", "__getattribute__", "__getattr__", "__builtins__"})
# event-loop methods (the loop object cannot be resolved statically)
_LOOP_METHODS = frozenset({"subprocess_exec", "subprocess_shell"})
_SAFE_KEYWORDS = frozenset(
    {"check", "capture_output", "text", "cwd", "stdout", "stderr", "stdin", "timeout"}
    | {"encoding", "errors", "universal_newlines", "input", "bufsize", "close_fds"}
)
_INTERPRETER = re.compile(
    r"(?:(?:python|pypy|jython|ipython)[\d.]*[a-z_-]*|py[\d.]*)(?:\.exe)?", re.IGNORECASE
)
_PIECES = re.compile(r"[\s=!:,;|&()\"'`$]+")
# argv[0] programs that run another command or Python (#2095's shell / env / wrapper list)
_WRAPPERS = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "cmd.exe", "powershell"}
    | {"pwsh", "env", "xargs", "nohup", "nice", "timeout", "time", "stdbuf", "sudo", "exec"}
    | {"uv", "uvx", "pytest", "py.test", "tox", "nox", "coverage", "pip", "pip3", "pipx"}
    | {"poetry", "hatch", "pdm", "rye", "conda", "pipenv", "make", "arch", "caffeinate", "pyenv"}
    | {"jupyter", "nbconvert", "ipython", "script"}
)
# wrapper words that count anywhere in an argv, not only as the program
_INNER_WRAPPERS = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "env", "xargs", "exec", "sudo"}
    | {"nohup", "nice", "timeout", "arch", "caffeinate", "pyenv", "uv", "uvx", "pytest", "tox"}
    | {"nox", "coverage", "-exec", "-execdir", "--execute", "nbconvert"}
)


Names = dict[str, set[str]]


class Ctx:
    """Cross-file view: per-path alias tables and a dotted-suffix index of candidate modules."""

    def __init__(self, files: dict[str, Names] | None = None, index=None) -> None:
        self.files = files or {}
        self.index: dict[str, set[str]] = index or {}

    def attr_of(self, marker: str, attr: str) -> set[str]:
        path = marker[1:]
        out = set(self.files.get(path, {}).get(attr, ()))
        out |= {"@" + p for p in self.index.get(f"{dotted(path)}.{attr}", ())}
        return out


def dotted(path: str) -> str:
    parts = path[:-3].split("/")
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def has_launcher(tree: ast.AST) -> bool:
    """True when ``tree`` holds one of the launch shapes in the module docstring."""
    from cairnwork.candidate_launch_modules import file_names

    return scan_tree(tree, file_names(tree, "", {}), Ctx())


def scan_tree(tree: ast.AST, names: Names, ctx: Ctx) -> bool:
    nodes = list(ast.walk(tree))
    calls = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    bases = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    names = _with_modules_aliases(nodes, names, ctx)
    exempt = _exempt_values(nodes, names, ctx)
    for node in nodes:
        if isinstance(node, (ast.Import, ast.ImportFrom)) and _launch_import(node):
            return True
        if isinstance(node, ast.Call) and _launch_call(node, names, ctx):
            return True
        if isinstance(node, ast.Subscript) and _modules_lookup(node.value, node.slice, names, ctx):
            return True
        if isinstance(node, ast.Name) and node.id == "__import__" and id(node) not in calls:
            return True  # ``imp = __import__``
        if isinstance(node, ast.Attribute) and node.attr in _DUNDER_REACH:
            if any(q in _VALUE_MODULES for q in _qualified(node.value, names, ctx)):
                return True  # ``subprocess.__dict__``
        if not isinstance(node, (ast.Name, ast.Attribute)) or id(node) in bases:
            continue
        if isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del)):
            continue
        for q in _qualified(node, names, ctx):
            if id(node) not in calls and (q in _LAUNCH_FUNCS or q in _COMPILE or q in _IMPORTERS):
                return True  # a launch function taken as a value
            if _process_reach(q) or _spawn_reach(q):
                return True  # ``mp.Pool``, ``venv.create``, a process module as a value
            if q.startswith("@") and id(node) not in exempt and id(node) not in calls:
                if _binds_launcher(q, ctx):
                    return True  # ``h = helper``: a launcher-binding candidate module as a value
            if q in _VALUE_MODULES and id(node) not in exempt and id(node) not in calls:
                return True  # a launcher module as a value: ``s = subprocess``, ``f(os)``
    return False


def _with_modules_aliases(nodes: list[ast.AST], names: Names, ctx: Ctx) -> Names:
    """``m = sys.modules``: the alias is ``sys.modules`` for the literal-lookup rule."""
    out = {k: set(v) for k, v in names.items()}
    for n in nodes:
        value = getattr(n, "value", None)
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and value is not None:
            if any(q == "sys.modules" for q in _qualified(value, out, ctx)):
                for t in n.targets if isinstance(n, ast.Assign) else [n.target]:
                    if isinstance(t, ast.Name):
                        out.setdefault(t.id, set()).add("sys.modules")
    return out


def _qualified(node: ast.AST, names: Names, ctx: Ctx) -> set[str]:
    if isinstance(node, ast.Name):
        return set(names.get(node.id, ()))
    if not isinstance(node, ast.Attribute):
        return set()
    bases = _qualified(node.value, names, ctx)
    out: set[str] = set()
    for base in bases:
        if base.startswith("@"):
            out |= ctx.attr_of(base, node.attr)
        else:
            out.add(f"{base}.{node.attr}")
    out |= {"@" + p for b in bases if not b.startswith("@") for p in ctx.index.get(f"{b}.{node.attr}", ())}
    if bases and node.attr in _MODULE_NAMES:
        out.add(node.attr)  # ``subprocess.os``, ``os.path.os``: a module imported by a module
    if not bases:  # ``C.s``, ``self.os``: an attribute named like a launcher alias bound anywhere
        out |= {q for q in names.get(node.attr, ()) if q in _VALUE_MODULES or q.startswith("@")}
    return out


def _under(name: str | None, modules: tuple[str, ...]) -> bool:
    return name is not None and any(name == m or name.startswith(m + ".") for m in modules)


def _process_reach(name: str | None) -> bool:
    return _under(name, _PROCESS_MODULES) and name not in _NO_SPAWN


def _spawn_reach(name: str | None) -> bool:
    return name is not None and (name in _SPAWN_NAMES or name.startswith(_SPAWN_PREFIXES))


def _exempt_values(nodes: list[ast.AST], names: Names, ctx: Ctx) -> set[int]:
    """Module arguments of ``getattr(os, 'getcwd')`` / ``monkeypatch.setattr(os, 'getcwd', f)``
    where the literal name is not a launch name; the call rule judges the launch names."""
    out: set[int] = set()
    defined = _defined_names(nodes)
    for n in nodes:
        if not (isinstance(n, ast.Call) and len(n.args) >= 2):
            continue
        func = n.func
        if isinstance(func, ast.Name):
            ok = func.id in _BUILTIN_ATTR and func.id not in defined
        else:  # only ``*.patch.object`` and ``monkeypatch.setattr`` / ``delattr``
            val = getattr(func, "value", None)
            attr = getattr(func, "attr", "")
            ok = (attr == "object" and isinstance(val, ast.Attribute) and val.attr == "patch") or (
                attr in {"setattr", "delattr"} and isinstance(val, ast.Name)
                and val.id == "monkeypatch" and val.id not in defined
            )
        if not ok:
            continue
        key = n.args[1]
        if not (isinstance(key, ast.Constant) and isinstance(key.value, str)):
            continue
        if any(
            f"{q}.{key.value}" in _LAUNCH_FUNCS
            or _process_reach(f"{q}.{key.value}")
            or _spawn_reach(f"{q}.{key.value}")
            or _reach_key(q, key.value)
            for q in _qualified(n.args[0], names, ctx)
        ):
            continue
        out.add(id(n.args[0]))
    return out


_BUILTIN_ATTR = frozenset({"getattr", "hasattr", "setattr", "delattr"})


def _defined_names(nodes: list[ast.AST]) -> set[str]:
    """Names the file itself defines or assigns (a user ``def getattr`` is not the builtin)."""
    out: set[str] = set()
    for n in nodes:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            out.add(n.name)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store):
            out.add(n.id)
        elif isinstance(n, ast.arg):
            out.add(n.arg)
    return out


def _reach_key(module: str, key: str) -> bool:
    """A literal ``getattr`` key that reaches a module, a dunder table or a launch name."""
    return (
        key in _DUNDER_REACH
        or key in _MODULE_NAMES
        or f"{module}.{key}" in _LAUNCH_MODULES
        or f"{module}.{key}" in _COMPILE
    )


def _binds_launcher(marker: str, ctx: Ctx) -> bool:
    """A candidate module (``@path``) whose alias table holds a launcher."""
    return any(
        v in _VALUE_MODULES or v in _LAUNCH_FUNCS or v in _COMPILE or _process_reach(v)
        or _spawn_reach(v)
        for vals in ctx.files.get(marker[1:], {}).values()
        for v in vals
    )


def _modules_lookup(base: ast.expr, key: ast.AST, names: Names, ctx: Ctx) -> bool:
    """``sys.modules['subprocess']``: a launcher module reached by its literal name."""
    if not any(q == "sys.modules" for q in _qualified(base, names, ctx)):
        return False
    return isinstance(key, ast.Constant) and _literal_module(key, _MODULES_BY_NAME)


_MODULES_BY_NAME = _LAUNCH_MODULES | set(_PROCESS_MODULES) | _CAPABILITY_MODULES


def _launch_import(node: ast.Import | ast.ImportFrom) -> bool:
    """A capability import (``ctypes``), a star import from a launcher module, or a spawning
    name; a plain ``import os`` binds a name whose uses are judged where they occur."""
    if isinstance(node, ast.Import):
        return any(a.name.split(".", 1)[0] in _CAPABILITY_MODULES for a in node.names)
    if node.level or not node.module:
        return False
    if node.module.split(".", 1)[0] in _CAPABILITY_MODULES:
        return True
    if any(a.name == "*" for a in node.names):
        return node.module in _LAUNCH_MODULES or _under(node.module, _PROCESS_MODULES)
    return any(
        _process_reach(f"{node.module}.{a.name}")
        or _spawn_reach(f"{node.module}.{a.name}")
        or f"{node.module}.{a.name}" in _LAUNCH_FUNCS
        for a in node.names
    )


def _launch_call(call: ast.Call, names: Names, ctx: Ctx) -> bool:
    if any(k.arg == "shell" and not _is_false(k.value) for k in call.keywords):
        return True
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in _LOOP_METHODS:
        return True
    targets = _qualified(func, names, ctx)
    if any(t in _ALWAYS for t in targets):
        return True
    for target in targets:
        if target in _ARGV_APIS and (_unsafe_keywords(call) or _unsafe_argv(call, target)):
            return True
        if target in _COMPILE and _workers(call):
            return True
    if isinstance(func, ast.Attribute) and func.attr in {"get", "pop", "__getitem__", "setdefault"}:
        if any(q == "sys.modules" for q in _qualified(func.value, names, ctx)):
            key = call.args[:1] or [k.value for k in call.keywords if k.arg == "key"]
            if key and _literal_module(key[0], _MODULES_BY_NAME):
                return True  # ``sys.modules.get('os')``
    by_name = any(t in _IMPORTERS for t in targets) or (
        isinstance(func, ast.Name) and func.id == "__import__"
    )
    if by_name:
        named = call.args[:1] or [k.value for k in call.keywords if k.arg == "name"]
        if named and _literal_module(named[0], _MODULES_BY_NAME):
            return True
        return False
    if isinstance(func, ast.Name) and func.id == "getattr" and len(call.args) >= 2:
        name = call.args[1]
        for module in _qualified(call.args[0], names, ctx):
            if module.startswith("@") and _binds_launcher(module, ctx):
                return True  # ``getattr(helper, 's')``
            if module not in _LAUNCH_MODULES:
                continue
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
                return True  # ``getattr(subprocess, n)``: a launch reached by name
            full = f"{module}.{name.value}"
            if full in _LAUNCH_FUNCS or _spawn_reach(full) or full in _COMPILE:
                return True
            if _reach_key(module, name.value):
                return True
    return False


def _workers(call: ast.Call) -> bool:
    """``compileall`` spawns a pool unless ``workers`` is literally 1 (default)."""
    if len(call.args) >= 9 or any(isinstance(a, ast.Starred) for a in call.args):
        return True
    for k in call.keywords:
        if k.arg is None:
            return True
        if k.arg == "workers":
            return not (isinstance(k.value, ast.Constant) and k.value.value == 1)
    return False


def _literal_module(arg: ast.AST, modules: frozenset[str] | set[str]) -> bool:
    if not (isinstance(arg, ast.Constant) and isinstance(arg.value, str)):
        return False  # a computed import is not a launch shape by itself
    return any(arg.value == m or arg.value.startswith(m + ".") for m in modules)


def _is_false(node: ast.expr) -> bool:
    return isinstance(node, ast.Constant) and node.value in (False, None, 0)


def _unsafe_keywords(call: ast.Call) -> bool:
    return any(k.arg is None or (k.arg not in _SAFE_KEYWORDS) for k in call.keywords)


def _unsafe_argv(call: ast.Call, target: str) -> bool:
    """Rule 1: argv not all literal, a Python interpreter, or a shell / env / wrapper."""
    args = list(call.args)
    if target.rsplit(".", 1)[1].startswith("spawn") and args:
        mode = args.pop(0)  # ``os.P_WAIT``: a mode constant, not argv
        if not (isinstance(mode, ast.Attribute) and mode.attr.startswith("P_")):
            return True
    words: list[str] = []
    for arg in args or [k.value for k in call.keywords if k.arg == "args"] or [None]:
        if isinstance(arg, (ast.List, ast.Tuple)):
            items: list[ast.expr | None] = list(arg.elts)
        else:
            items = [arg]
        for item in items or [None]:
            if not (isinstance(item, ast.Constant) and isinstance(item.value, str)):
                return True
            words.append(item.value)
    tokens = [t for w in words for t in _split(w)]
    pieces = [posixpath.basename(p).casefold() for t in tokens for p in _PIECES.split(t) if p]
    first = posixpath.basename(tokens[0]).casefold() if tokens else ""
    return (
        not tokens
        or first in _WRAPPERS
        or any(_INTERPRETER.fullmatch(p) or p in _INNER_WRAPPERS for p in pieces)
    )


def _split(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()

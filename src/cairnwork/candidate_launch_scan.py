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
_LAUNCH_MODULES = frozenset({"subprocess", "os", "posix", "nt", "pty", "runpy", "multiprocessing"})
# event-loop methods (the loop object cannot be resolved statically)
_LOOP_METHODS = frozenset({"subprocess_exec", "subprocess_shell"})
_SAFE_KEYWORDS = frozenset(
    {"check", "capture_output", "text", "cwd", "stdout", "stderr", "stdin", "timeout"}
    | {"encoding", "errors", "universal_newlines", "input", "bufsize", "close_fds"}
)
_INTERPRETER = re.compile(r"(?:python|pypy|jython|ipython|py)[\d.]*[a-z]?(?:\.exe)?")
# argv[0] programs that run another command or Python (#2095's shell / env / wrapper list)
_WRAPPERS = frozenset(
    {"sh", "bash", "zsh", "dash", "ksh", "fish", "csh", "tcsh", "cmd", "cmd.exe", "powershell"}
    | {"pwsh", "env", "xargs", "nohup", "nice", "timeout", "time", "stdbuf", "sudo", "exec"}
    | {"uv", "uvx", "pytest", "py.test", "tox", "nox", "coverage", "pip", "pip3", "pipx"}
    | {"poetry", "hatch", "pdm", "rye", "conda", "pipenv", "make"}
)


def has_launcher(tree: ast.AST) -> bool:
    """True when ``tree`` holds one of the launch shapes in the module docstring."""
    names = _aliases(tree)
    calls = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    bases = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)) and _launch_import(node):
            return True
        if isinstance(node, ast.Call) and _launch_call(node, names):
            return True
        if isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in calls:
            if _qualified(node, names) in _LAUNCH_FUNCS:
                return True  # a launch function taken as a value
        if isinstance(node, (ast.Name, ast.Attribute)) and id(node) not in bases:
            if _process_reach(_qualified(node, names)):
                return True  # ``mp.Pool``, ``process.mp``, a process module taken as a value
    return False


def _aliases(tree: ast.AST) -> dict[str, str]:
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".", 1)[0]
                out[a.asname or top] = a.name if a.asname else top
        elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
            for a in node.names:
                out[a.asname or a.name] = f"{node.module}.{a.name}"
    return out


def _qualified(node: ast.AST, names: dict[str, str]) -> str | None:
    if isinstance(node, ast.Name):
        return names.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _qualified(node.value, names)
        return None if base is None else f"{base}.{node.attr}"
    return None


def _under(name: str | None, modules: tuple[str, ...]) -> bool:
    return name is not None and any(name == m or name.startswith(m + ".") for m in modules)


def _process_reach(name: str | None) -> bool:
    return _under(name, _PROCESS_MODULES) and name not in _NO_SPAWN


def _launch_import(node: ast.Import | ast.ImportFrom) -> bool:
    """``from multiprocessing import Pool`` / ``from subprocess import *``; a plain ``import``
    binds a name whose uses are judged where they occur."""
    if isinstance(node, ast.Import) or node.level or not node.module:
        return False
    if any(a.name == "*" for a in node.names):
        return node.module in _LAUNCH_MODULES or _under(node.module, _PROCESS_MODULES)
    return any(
        _process_reach(f"{node.module}.{a.name}") or f"{node.module}.{a.name}" in _LAUNCH_FUNCS
        for a in node.names
    )


def _launch_call(call: ast.Call, names: dict[str, str]) -> bool:
    if any(k.arg == "shell" and not _is_false(k.value) for k in call.keywords):
        return True
    func = call.func
    if isinstance(func, ast.Attribute) and func.attr in _LOOP_METHODS:
        return True
    target = _qualified(func, names)
    if target in _ALWAYS:
        return True
    if target in _ARGV_APIS:
        return _unsafe_keywords(call) or _unsafe_argv(call, target)
    by_name = target in {"importlib.import_module", "builtins.__import__"} or (
        isinstance(func, ast.Name) and func.id == "__import__"
    )
    if by_name and call.args:
        return _literal_module(call.args[0], _LAUNCH_MODULES | set(_PROCESS_MODULES))
    if isinstance(func, ast.Name) and func.id == "getattr" and len(call.args) >= 2:
        module, name = _qualified(call.args[0], names), call.args[1]
        if module in _LAUNCH_MODULES:  # ``getattr(subprocess, n)``: a launch reached by name
            if not (isinstance(name, ast.Constant) and isinstance(name.value, str)):
                return True
            return f"{module}.{name.value}" in _LAUNCH_FUNCS
    return False


def _literal_module(arg: ast.expr, modules: frozenset[str] | set[str]) -> bool:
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
    tokens = [posixpath.basename(t).casefold() for w in words for t in _split(w)]
    # every token, so ``['git', 'submodule', 'foreach', 'python x.py']`` names Python too
    return not tokens or tokens[0] in _WRAPPERS or any(_INTERPRETER.fullmatch(t) for t in tokens)


def _split(text: str) -> list[str]:
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()

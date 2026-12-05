"""Fail-closed launcher scan for the stdlib-root gate (#2095).

A tree "launches" when any source spells a way to start a process or run code it cannot see:
a spawn API, a Python interpreter name, an executor or loader, an import-system hook, the process
environment (which redirects whatever a library spawns internally), or reflection with a computed
name. The scan matches names wherever they occur (imports, aliases, attributes, arguments, string
constants), so aliasing, callables taken as values and literal string resolvers are covered without
listing call shapes. The one exemption is a direct ``subprocess.<call>`` whose argv is all literals
naming a plain program that runs no configured or user code (``git`` is not one: hooks, filters
and config run arbitrary commands)."""

from __future__ import annotations

import ast
import posixpath
import re

# any word containing one of these reaches process creation
_SPAWN = ("subprocess", "popen", "spawn", "fork")
# whole words or ``_``-separated parts naming executors, loaders, serialisers and import hooks
_PARTS = frozenset(
    {"system", "pty", "runpy", "getoutput", "getstatusoutput", "multiprocessing"}
    | {"processpoolexecutor", "pytester", "testdir", "runpython", "startfile", "webbrowser"}
    | {"ctypes", "cffi", "executable", "pexpect", "plumbum", "sarge", "execnet", "delegator"}
    | {"envoy", "sh", "pip", "ensurepip", "venv", "virtualenv", "tox", "nox", "pickle"}
    | {"cpickle", "marshal", "dill", "cloudpickle", "shelve", "timeit", "pdb", "bdb"}
    | {"cprofile", "profile", "trace", "runctx", "runcall", "doctest", "interact"}
    | {"interactiveinterpreter", "interactiveconsole", "sourcefileloader", "load_module"}
    | {"sourcelessfileloader", "extensionfileloader", "zipimporter", "zipimport", "pager"}
    | {"pipepager", "dictconfig", "fileconfig", "createprocess", "winapi", "testcapi"}
    | {"interpreters", "subinterpreters", "meta_path", "path_hooks", "path_importer_cache"}
    | {"addsitedir", "pth", "sitecustomize", "usercustomize", "discover", "testloader"}
    | {"load_dynamic", "create_dynamic", "dlopen"}
    # the process environment: a child or a library's internal spawn reads it
    | {"environ", "environb", "putenv", "unsetenv", "setenv", "delenv"}
)
_EXEC = re.compile(r"f?exec[lvpe]*")
_INTERPRETER = re.compile(r"(?:python|pypy|jython|ipython)[\d.]*[a-z]?(?:\.exe)?")
# reflection that reaches any attribute, frame, object or code without spelling its name
_REFLECT = frozenset(
    {"__import__", "__dict__", "__getattribute__", "__subclasses__", "__globals__"}
    | {"__builtins__", "builtins", "__code__", "__reduce__", "__reduce_ex__", "f_globals"}
    | {"f_builtins", "f_locals", "gi_frame", "tb_frame", "getmembers", "codetype"}
    | {"functiontype", "co_code", "co_names", "co_consts", "get_objects", "get_referrers"}
    | {"get_referents"}
)
_BUILTIN_REFLECT = frozenset({"eval", "compile", "vars", "globals", "locals", "dir", "breakpoint"})
# resolvers that are safe only with literal names (the literal is then scanned like any string)
_LITERAL_ONLY = frozenset(
    {"getattr", "getattr_static", "import_module", "attrgetter", "methodcaller", "locate"}
    | {"get_field", "import_string", "find_class", "resolve", "resolve_name", "ForwardRef"}
    | {"evaluate_forward_ref", "_evaluate", "_importer"}
)
_SUBPROCESS_CALLS = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_SAFE_KEYWORDS = frozenset(
    {"check", "capture_output", "text", "cwd", "stdout", "stderr", "stdin", "timeout"}
    | {"encoding", "errors", "universal_newlines", "input"}
)
_PLAIN_PROGRAMS = frozenset(
    {"echo", "true", "false", "printf", "pwd", "uname", "whoami", "date", "id", "hostname"}
    | {"sleep", "ls", "cat", "wc", "head", "tail"}
)
_ENV_READ_METHODS = frozenset({"get", "keys", "items", "values", "copy"})
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def has_launcher(tree: ast.AST) -> bool:
    """True when any unexempted node of ``tree`` spells a launch or code-execution reach."""
    trusted: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            trusted.update(id(a) for a in node.names if a.name == "subprocess" and not a.asname)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            trusted.add(id(node.value))  # a bare string statement has no effect
        elif isinstance(node, ast.Call):
            func = _exempt_func(node)
            if func is not None:
                trusted.update((id(func), id(func.value)))
                for k in node.keywords:
                    if isinstance(k.value, ast.Attribute) and _stream_constant(k.value):
                        trusted.update((id(k.value), id(k.value.value)))
            elif _literal_resolver(node):
                trusted.add(id(node.func))
        trusted.update(id(n) for n in _env_reads(node))
    return any(
        _reaches(word, node, is_text)
        for node in ast.walk(tree)
        if id(node) not in trusted
        for word, is_text in _words(node)
    )


def _words(node: ast.AST):
    if isinstance(node, ast.Constant):
        value = node.value
        if isinstance(value, bytes):
            value = value.decode("latin-1")
        if isinstance(value, str):
            yield from ((word, True) for word in _WORD.findall(value))
            yield from ((posixpath.basename(word), True) for word in value.split())
        return
    for field, value in ast.iter_fields(node):
        if field in {"type_comment", "kind"} or (field == "module" and getattr(node, "level", 0)):
            continue  # a relative ``from .x`` names an own module, scanned as its own file
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str):
                yield from ((part, False) for part in item.split("."))


def _reaches(word: str, node: ast.AST, is_text: bool) -> bool:
    folded = word.casefold()
    if _INTERPRETER.fullmatch(folded) or any(s in folded for s in _SPAWN):
        return True
    if folded in _REFLECT or folded in _PARTS:
        return True
    if any(part in _PARTS or _EXEC.fullmatch(part) for part in folded.split("_") if part):
        return True
    if is_text:
        return folded == "eval"
    if isinstance(node, ast.Name) and word in _BUILTIN_REFLECT:
        return True
    return word in _LITERAL_ONLY  # trusted literal-name calls were skipped above


def _literal_resolver(call: ast.Call) -> bool:
    func = call.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", None)
    if name not in _LITERAL_ONLY or any(k.arg is None for k in call.keywords):
        return False
    if name in {"getattr", "getattr_static"}:
        names: list[ast.expr | None] = list(call.args[1:2]) or [None]
    elif name == "attrgetter":
        names = list(call.args)
    else:
        names = list(call.args[:1])
    return all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in names)


def _exempt_func(call: ast.Call) -> ast.Attribute | None:
    """The ``subprocess.<call>`` node of a literal plain-program launch, else None."""
    func, args = call.func, call.args
    if not (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "subprocess"
        and func.attr in _SUBPROCESS_CALLS
        and len(args) == 1
        and isinstance(args[0], (ast.List, ast.Tuple))
        and args[0].elts
        and all(k.arg in _SAFE_KEYWORDS for k in call.keywords)
    ):
        return None
    head = args[0].elts[0]
    if not (isinstance(head, ast.Constant) and head.value in _PLAIN_PROGRAMS):
        return None
    literal = all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in args[0].elts)
    return func if literal else None


def _env_reads(node: ast.AST) -> list[ast.AST]:
    """``os.environ`` nodes in a read-only shape (``[k]`` load, ``.get``/``.copy``…, ``in``,
    ``dict(...)``); every other use, aliases and writes included, still counts as a launcher."""
    if isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
        refs = [node.value]
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        refs = [node.func.value] if node.func.attr in _ENV_READ_METHODS else []
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        refs = list(node.args) if node.func.id == "dict" and len(node.args) == 1 else []
    elif isinstance(node, ast.Compare) and all(
        isinstance(o, (ast.In, ast.NotIn)) for o in node.ops
    ):
        refs = list(node.comparators)
    else:
        return []
    out: list[ast.AST] = []
    for ref in refs:
        if (
            isinstance(ref, ast.Attribute)
            and isinstance(ref.value, ast.Name)
            and ref.value.id == "os"
            and ref.attr in {"environ", "environb"}
        ):
            out.extend((ref, ref.value))
    return out


def _stream_constant(node: ast.Attribute) -> bool:
    """``subprocess.PIPE`` / ``DEVNULL`` / ``STDOUT`` passed to an exempt call's stream keyword."""
    return (
        isinstance(node.value, ast.Name)
        and node.value.id == "subprocess"
        and node.attr in {"PIPE", "DEVNULL", "STDOUT"}
    )

"""Fail-closed launcher scan for the stdlib-root gate (#2095).

A tree "launches" unless every source stays inside an allowlist. Two rules, both fail closed:

1. Imports: a module outside ``_SAFE_MODULES`` and not one of the tree's own modules counts
   (third-party code, unlisted stdlib and wrappers may spawn internally). The hub modules
   ``os``/``sys``/``importlib``/``logging`` pass only as ``hub.<listed attribute>``: an alias,
   an unlisted member (``sys.modules``, ``importlib.util``) or the bare module as a value counts.
2. Words: any source that spells a way to start a process or run code it cannot see counts: a
   spawn API, an interpreter name, an executor, loader or import hook, the process environment
   beyond a read, ``eval``/``exec``/``compile``, or reflection with a computed name. Names match
   wherever they occur (imports, aliases, attributes, arguments, string constants), so aliasing
   and callables taken as values are covered without listing call shapes.

The one exemption is a direct ``subprocess.<call>`` whose argv is all literals naming a plain
program that runs no configured or user code (``git`` is not one: hooks, filters and config run
arbitrary commands)."""

from __future__ import annotations

import ast
import posixpath
import re
from collections.abc import Iterable

# stdlib modules that neither start processes nor load code by name (beyond what rule 2 sees)
_SAFE_MODULES = frozenset(
    {"__future__", "abc", "argparse", "array", "ast", "asyncio", "base64", "binascii", "bisect"}
    | {"bz2", "calendar", "cmath", "codecs", "collections", "collections.abc", "concurrent"}
    | {"concurrent.futures", "contextlib", "contextvars", "copy", "csv", "dataclasses"}
    | {"datetime", "decimal", "difflib", "enum", "errno", "fnmatch", "fractions", "functools"}
    | {"gc", "glob", "gzip", "hashlib", "heapq", "hmac", "html", "importlib", "io", "ipaddress"}
    | {"itertools", "json", "keyword", "logging", "lzma", "math", "numbers", "operator", "os"}
    | {"os.path", "pathlib", "pprint", "pytest", "queue", "random", "re", "reprlib", "secrets"}
    | {"shutil", "signal", "stat", "statistics", "string", "struct", "subprocess", "sys"}
    | {"tempfile", "textwrap", "threading", "time", "token", "tokenize", "traceback", "types"}
    | {"typing", "unicodedata", "urllib.parse", "warnings", "weakref", "zlib"}
)
# hub modules and the only attributes a tree may use from them (ALL_CAPS constants also pass)
_HUB_ATTRS = {
    "os": frozenset(
        {"path", "sep", "altsep", "extsep", "linesep", "pathsep", "curdir", "pardir", "devnull"}
        | {"name", "getcwd", "chdir", "listdir", "scandir", "walk", "makedirs", "mkdir"}
        | {"remove", "unlink", "removedirs", "rename", "replace", "rmdir", "stat", "lstat"}
        | {"fstat", "chmod", "utime", "access", "symlink", "readlink", "link", "fspath"}
        | {"fsencode", "fsdecode", "PathLike", "DirEntry", "getpid", "cpu_count", "urandom"}
        | {"environ", "environb", "getenv", "open", "close", "read", "write", "fdopen", "pipe"}
        | {"getuid", "geteuid", "umask", "truncate", "fsync", "isatty", "get_terminal_size"}
        | {"error", "strerror", "stat_result", "uname", "times"}
    ),
    "sys": frozenset(
        {"argv", "path", "version", "version_info", "platform", "stdout", "stderr", "stdin"}
        | {"exit", "maxsize", "byteorder", "getrecursionlimit", "setrecursionlimit"}
        | {"getsizeof", "implementation", "exc_info", "exception", "float_info", "intern"}
        | {"hexversion", "getdefaultencoding", "getfilesystemencoding", "flags"}
        | {"stdlib_module_names", "builtin_module_names", "dont_write_bytecode", "getrefcount"}
    ),
    "importlib": frozenset({"import_module", "invalidate_caches"}),
    # ``pytest.main`` / ``Config`` / plugin managers load modules by name in-process
    "pytest": frozenset(
        {"mark", "raises", "fixture", "param", "approx", "skip", "fail", "xfail", "warns"}
        | {"importorskip", "MonkeyPatch", "FixtureRequest", "TempPathFactory", "CaptureFixture"}
        | {"LogCaptureFixture", "deprecated_call", "ExitCode", "UsageError", "PytestWarning"}
    ),
    "logging": frozenset(
        {"getLogger", "basicConfig", "Logger", "LoggerAdapter", "Handler", "StreamHandler"}
        | {"FileHandler", "NullHandler", "Formatter", "Filter", "LogRecord", "debug", "info"}
        | {"warning", "error", "exception", "critical", "log", "disable", "captureWarnings"}
        | {"getLevelName", "root", "shutdown"}
    ),
}
# literal-name resolvers that import their argument: trusted only for an allowlisted module
_IMPORTERS = frozenset(
    {"import_module", "import_string", "locate", "resolve_name", "_importer", "importorskip"}
)
# runs source text as code under any spelling (``re.compile`` alone is trusted)
_CODE_RUNNERS = frozenset({"eval", "exec", "compile", "breakpoint"})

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
    | {"load_dynamic", "create_dynamic", "dlopen", "pluginmanager", "pytestpluginmanager"}
    | {"import_plugin", "consider_module", "consider_preparse", "getfixturevalue"}
    | {"syspath_prepend"}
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
    | {"get_referents", "__self__", "__loader__", "__spec__", "__annotations__", "__getattr__"}
    | {"get_type_hints", "get_annotations"}
)
_BUILTIN_REFLECT = frozenset({"vars", "globals", "locals", "dir", "help"})
# resolvers that are safe only with literal names (the literal is then scanned like any string)
_LITERAL_ONLY = frozenset(
    {"getattr", "getattr_static", "import_module", "attrgetter", "methodcaller", "locate"}
    | {"get_field", "import_string", "find_class", "resolve", "resolve_name", "ForwardRef"}
    | {"evaluate_forward_ref", "_evaluate"}
    | _IMPORTERS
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


def has_launcher(tree: ast.AST, own: frozenset[str] = frozenset()) -> bool:
    """True when ``tree`` imports a module outside the allowlist (``own`` names the tree's
    own top-level modules), reaches a hub module beyond its listed attributes, or any
    unexempted node spells a launch or code-execution reach."""
    trusted = _trusted(tree, own)
    parents = {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    return any(
        _outside_allowlist(node, own, parents)
        or (id(node) not in trusted and any(_reaches(w, node, t) for w, t in _words(node)))
        for node in ast.walk(tree)
    )


def own_modules(paths: Iterable[str]) -> frozenset[str]:
    """Top-level names the tree's own files define: ``x.py`` or ``x/__init__.py``, at the root
    or under ``src/``. A namespace directory is not one (an installed package wins over it)."""
    out: set[str] = set()
    for path in paths:
        parts = path.split("/")
        parts = parts[1:] if parts[0] == "src" else parts
        if len(parts) == 1 and parts[0].endswith(".py"):
            out.add(parts[0][:-3])
        elif len(parts) == 2 and parts[1] == "__init__.py":
            out.add(parts[0])
    return frozenset(out)


def _trusted(tree: ast.AST, own: frozenset[str]) -> set[int]:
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
            elif _literal_resolver(node, own):
                trusted.add(id(node.func))
        elif isinstance(node, ast.Attribute) and node.attr == "compile":
            if isinstance(node.value, ast.Name) and node.value.id == "re":
                trusted.add(id(node))  # a regular expression, not code
        trusted.update(id(n) for n in _env_reads(node))
    return trusted


def _outside_allowlist(node: ast.AST, own: frozenset[str], parents: dict[int, ast.AST]) -> bool:
    """An import of an unlisted module, a hub imported under another name or by an unlisted
    member, or a hub name used other than as ``hub.<listed attribute>``."""
    if isinstance(node, ast.Import):
        return any(
            not _known(a.name, own) or (a.asname is not None and a.name in _HUB_ATTRS)
            for a in node.names
        )
    if isinstance(node, ast.ImportFrom):
        if any(_hub_name(a.name) for a in node.names):
            return True  # ``from pathlib import os``: a hub reached sideways
        if node.level:
            return False  # an own module, scanned as its own file
        hub = _HUB_ATTRS.get(node.module or "")
        return not _known(node.module or "", own) or (
            hub is not None and any(not _hub_attr(hub, a.name) for a in node.names)
        )
    if isinstance(node, ast.Attribute) and _hub_name(node.attr):
        return True  # ``pathlib.os`` / ``tempfile._os``: a hub reached through another module
    if isinstance(node, ast.Call):
        return _string_target(node, own)
    if isinstance(node, ast.Name) and node.id in _HUB_ATTRS and not isinstance(node.ctx, ast.Store):
        parent = parents.get(id(node))
        return not (
            isinstance(parent, ast.Attribute)
            and parent.value is node
            and _hub_attr(_HUB_ATTRS[node.id], parent.attr)
        )
    return False


def _known(module: str, own: frozenset[str]) -> bool:
    return module in _SAFE_MODULES or module.split(".", 1)[0] in own


def _hub_name(name: str) -> bool:
    return name.lstrip("_") in _HUB_ATTRS


def _hub_attr(allowed: frozenset[str], attr: str) -> bool:
    return attr in allowed or attr.isupper()  # constants such as os.O_RDONLY


def _words(node: ast.AST):
    if isinstance(node, (ast.Constant, ast.BinOp, ast.JoinedStr)):
        value = _folded(node)  # ``'p' + 'th'`` is scanned as ``'pth'``
        if value is not None:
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


def _folded(node: ast.AST) -> str | None:
    """The text of a string constant, or of a ``+`` / f-string built only from constants."""
    if isinstance(node, ast.Constant):
        value = node.value
        value = value.decode("latin-1") if isinstance(value, bytes) else value
        return value if isinstance(value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _folded(node.left), _folded(node.right)
        return None if left is None or right is None else left + right
    if isinstance(node, ast.JoinedStr):
        parts = [_folded(v.value if isinstance(v, ast.FormattedValue) else v) for v in node.values]
        return None if None in parts else "".join(p or "" for p in parts)
    return None


def _reaches(word: str, node: ast.AST, is_text: bool) -> bool:
    folded = word.casefold()
    if _INTERPRETER.fullmatch(folded) or any(s in folded for s in _SPAWN):
        return True
    if folded.startswith("pytest_"):  # a plugin hook or ``pytest_plugins``: loads by name
        return True
    if folded in _REFLECT or folded in _PARTS:
        return True
    if any(part in _PARTS or _EXEC.fullmatch(part) for part in folded.split("_") if part):
        return True
    if is_text:
        return folded == "eval"
    if word in _CODE_RUNNERS:  # as a name, an attribute (``tcl.eval``) or an imported member
        return True
    if isinstance(node, ast.Name) and word in _BUILTIN_REFLECT:
        return True
    return word in _LITERAL_ONLY  # trusted literal-name calls were skipped above


def _literal_resolver(call: ast.Call, own: frozenset[str]) -> bool:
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
    if not all(isinstance(a, ast.Constant) and isinstance(a.value, str) for a in names):
        return False
    # an importer loads its literal by name: only an allowlisted or own module is known
    return name not in _IMPORTERS or all(
        isinstance(a, ast.Constant) and _known_leaf(str(a.value).replace(":", "."), own)
        for a in names
    )


def _known_leaf(module: str, own: frozenset[str]) -> bool:
    """A module loaded by name: allowlisted or own, and not a hub (its result is a value
    whose attributes the hub rule cannot see)."""
    return _known(module, own) and not _hub_name(module.split(".", 1)[0])


def _string_target(call: ast.Call, own: frozenset[str]) -> bool:
    """``monkeypatch.setattr('mod.attr', v)`` / ``delattr('mod.attr')`` import ``mod`` by name:
    only a literal naming an allowlisted or own module (and a listed hub attribute) passes."""
    func = call.func
    if not (isinstance(func, ast.Attribute) and func.attr in {"setattr", "delattr"}):
        return False
    if any(isinstance(a, ast.Starred) for a in call.args) or not call.args:
        return bool(call.args)
    first = call.args[0]
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        module, _, attr = first.value.rpartition(".")
        hub = _HUB_ATTRS.get(module)
        return not (module and _known(module, own) and (hub is None or _hub_attr(hub, attr)))
    string_form = len(call.args) == (2 if func.attr == "setattr" else 1)
    return string_form or not isinstance(first, (ast.Name, ast.Attribute, ast.Call))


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

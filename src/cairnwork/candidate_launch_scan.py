"""Fail-closed launcher scan for the stdlib-root gate (#2095).

A tree "launches" when any source spells a way to start a process or run code it cannot see:
a spawn API, a Python interpreter name, an executor or loader, or reflection with a computed name.
The scan matches names wherever they occur (imports, aliases, attributes, arguments, string
constants), so aliasing, callables taken as values and literal string resolvers are covered
without listing call shapes. The one exemption is a direct ``subprocess.<call>`` whose argv is all
literals naming a known non-Python program with an allowlisted argument shape, and it only holds
while the tree never touches the process environment (which could redirect that program)."""

from __future__ import annotations

import ast
import posixpath
import re

_PARTS = frozenset(
    {
        "subprocess",
        "popen",
        "system",
        "fork",
        "forkpty",
        "pty",
        "runpy",
        "getoutput",
        "getstatusoutput",
        "multiprocessing",
        "processpoolexecutor",
        "pytester",
        "testdir",
        "runpython",
        "startfile",
        "webbrowser",
        "ctypes",
        "cffi",
        "executable",
        "pexpect",
        "plumbum",
        "sarge",
        "execnet",
        "delegator",
        "envoy",
        "sh",
        "pip",
        "ensurepip",
        "venv",
        "virtualenv",
        "tox",
        "nox",
        "pickle",
        "cpickle",
        "marshal",
        "dill",
        "cloudpickle",
        "shelve",
        "timeit",
        "pdb",
        "bdb",
        "cprofile",
        "interactiveinterpreter",
        "interactiveconsole",
        "sourcefileloader",
        "sourcelessfileloader",
        "extensionfileloader",
        "zipimporter",
        "zipimport",
        "load_module",
    }
)
_EXEC = re.compile(r"(?:f?exec|spawn)[lvpe]*")
_INTERPRETER = re.compile(r"(?:python|pypy|jython|ipython)[\d.]*[a-z]?(?:\.exe)?")
# reflection that reaches any attribute, frame or builtin without spelling its name
_REFLECT = frozenset(
    {
        "__import__",
        "__dict__",
        "__getattribute__",
        "__subclasses__",
        "__globals__",
        "__builtins__",
        "builtins",
        "__code__",
        "__reduce__",
        "__reduce_ex__",
        "f_globals",
        "f_builtins",
        "f_locals",
        "gi_frame",
        "tb_frame",
        "getmembers",
    }
)
_BUILTIN_REFLECT = frozenset({"eval", "compile", "vars", "globals", "locals", "dir", "breakpoint"})
# resolvers that are safe only with literal names (the literal is then scanned like any string)
_LITERAL_ONLY = frozenset(
    {
        "getattr",
        "getattr_static",
        "import_module",
        "attrgetter",
        "methodcaller",
        "locate",
        "get_field",
        "import_string",
        "find_class",
        "resolve",
    }
)
_ENV = frozenset({"environ", "environb", "putenv", "unsetenv", "setenv", "delenv"})
_SUBPROCESS_CALLS = frozenset({"run", "call", "check_call", "check_output", "Popen"})
_SAFE_KEYWORDS = frozenset(
    {
        "check",
        "capture_output",
        "text",
        "cwd",
        "stdout",
        "stderr",
        "stdin",
        "timeout",
        "encoding",
        "errors",
        "universal_newlines",
        "input",
    }
)
_PLAIN_PROGRAMS = frozenset(
    {"echo", "true", "false", "printf", "pwd", "uname", "whoami", "date", "id", "hostname"}
    | {"sleep", "ls", "cat", "wc", "head", "tail"}
)
_GIT_SUBCOMMANDS = frozenset(
    {"init", "add", "commit", "status", "log", "diff", "show", "rev-parse", "ls-files"}
    | {"ls-tree", "cat-file", "branch", "checkout", "switch", "tag", "reset", "rm", "mv"}
)
_GIT_CONFIG_KEYS = frozenset({"user.name", "user.email", "commit.gpgsign", "init.defaultBranch"})
_GIT_FLAGS = frozenset(
    {"-q", "--quiet", "-m", "-qm", "-am", "-a", "-A", "--all", "--allow-empty", "--no-verify"}
    | {"-b", "-B", "--initial-branch", "--porcelain", "--short", "-s", "--oneline", "-n"}
    | {"--format", "--pretty", "--name-only", "--name-status", "--stat", "--cached"}
    | {"--staged", "-f", "--force", "--hard", "--soft", "--mixed", "-u", "--no-gpg-sign"}
    | {"--author", "--date", "--verify", "--abbrev-ref", "--show-toplevel", "-z", "-r"}
    | {"--no-edit", "--amend", "--tags", "-l", "--list", "-d", "-D", "--detach"}
)
_WORD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def launch_signals(tree: ast.AST) -> tuple[bool, bool, bool]:
    """Return (unexempted launch reach, exempt call present, environment touched)."""
    trusted: set[int] = set()
    exempt = False
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            trusted.update(id(a) for a in node.names if a.name == "subprocess" and not a.asname)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant):
            trusted.add(id(node.value))  # a bare string statement has no effect
        elif isinstance(node, ast.Call):
            func = _exempt_func(node)
            if func is not None:
                exempt = True
                trusted.update((id(func), id(func.value)))
            elif _literal_resolver(node):
                trusted.add(id(node.func))
    reach = env = False
    for node in ast.walk(tree):
        if id(node) in trusted:
            continue
        for word, is_text in _words(node):
            env = env or word in _ENV
            if not reach:
                reach = _reaches(word, node, is_text)
    return reach, exempt, env


def has_launcher(tree: ast.AST) -> bool:
    reach, exempt, env = launch_signals(tree)
    return reach or (exempt and env)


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
        if field in {"type_comment", "kind"}:
            continue
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str):
                yield from ((part, False) for part in item.split("."))


def _reaches(word: str, node: ast.AST, is_text: bool) -> bool:
    if _INTERPRETER.fullmatch(word):
        return True
    folded = word.casefold()
    if folded in _REFLECT or folded in _PARTS:
        return True
    if any(part in _PARTS or _EXEC.fullmatch(part) for part in folded.split("_") if part):
        return True
    if is_text:
        return folded in {"eval", "exec"}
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
    """The ``subprocess.<call>`` node of a literal known-program launch, else None."""
    func, args = call.func, call.args
    if not (
        isinstance(func, ast.Attribute)
        and isinstance(func.value, ast.Name)
        and func.value.id == "subprocess"
        and func.attr in _SUBPROCESS_CALLS
        and len(args) == 1
        and isinstance(args[0], (ast.List, ast.Tuple))
        and all(k.arg in _SAFE_KEYWORDS for k in call.keywords)
    ):
        return None
    elements = args[0].elts
    words = [e.value for e in elements if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    if len(words) != len(elements):
        return None
    return func if _known_program(words) else None


def _known_program(words: list[str]) -> bool:
    if not words:
        return False
    if words[0] in _PLAIN_PROGRAMS:
        return True
    if words[0] != "git" or len(words) < 2:
        return False
    if words[1] == "config":
        return len(words) == 4 and words[2] in _GIT_CONFIG_KEYS
    if words[1] not in _GIT_SUBCOMMANDS:
        return False
    return all(not w.startswith("-") or w.split("=", 1)[0] in _GIT_FLAGS for w in words[2:])

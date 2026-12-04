"""#2045 shared shape check, parts 2 and 3: environment writes (a consumer calls
``module_env_writes``; a ``(None, None)`` pair means *unseen*) and pytest runs (a consumer calls
``module_pytest_runs``; ``[None]`` means unseen):

* ``env_writes(node, aliases)``: the ``(key, value)`` pairs one statement or call writes.
* ``environ_escapes(module, aliases)``: nodes that *take* ``os.environ`` / ``os.environb`` /
  ``session.env`` like a ``sys.path`` object: any use that is not a known read (``[k]``, ``.get``,
  ``in``, ``.copy()``, iteration, ``{**os.environ}``, ``dict()``, ``len``, a runner's ``env=``) or
  a known write (store, ``update``, ``|=``, ``setitem``, ``patch.dict``).
* ``module_env_writes(module, aliases)``: all pairs plus one unseen pair per escape."""

from __future__ import annotations

import ast
import builtins
import re
import shlex

_ENVIRON = frozenset({"os.environ", "os.environb", "session.env"})  # session: nox's argument
_RUNNERS = {f"subprocess.{f}" for f in ("run", "Popen", "call", "check_call", "check_output")}
_RUNNERS |= {"session.run", "session.run_install", "session.install", "session.run_always"}
_RUNNERS |= {f"asyncio.create_subprocess_{f}" for f in ("exec", "shell")}
_EXECS = re.compile(r"os\.(exec|spawn|posix_spawn)(\w*)")
_SHELLS = frozenset({"os.system", "os.popen", "subprocess.getoutput", "subprocess.getstatusoutput"})
_GUARDED = frozenset({"os", "sys", "site", "subprocess", "pytest", "_pytest", "runpy", "asyncio"})
_READERS = {"dict", "len", "list", "sorted", "set", "tuple", "print", "repr", "str", "copy.copy"}
_METHODS = {"get", "copy", "items", "keys", "values", "update", "setdefault", "pop", "clear"}
_METHODS |= {"__getitem__", "__setitem__", "__delitem__", "__contains__", "__ior__", "popitem"}
_HANDED = _ENVIRON | {"os", "os.putenv"}  # handed to an unknown call, they may be written
Pair = tuple[str | None, ast.expr | None]
UNSEEN: Pair = (None, None)


def import_aliases(module: ast.AST) -> dict[str, str]:
    """Local name to dotted name for each import (``import os as o``: ``o: os``), each name a
    guarded ``from os import *`` may bind, and each name assigned such a name (``e = os.environ``).
    A name also bound another way (assignment, def, argument, loop, relative or second import)
    maps behind ``?``: it may not be what it names, so what is reached through it is unseen."""
    names: dict[str, str] = {}
    bound: set[str] = set()
    stars: list[str] = []
    for node in ast.walk(module):
        pairs: list[tuple[str, str | None]] = []
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                pairs.append((a.asname or top, a.name if a.asname else top))
        elif isinstance(node, ast.ImportFrom):
            real = node.module if not node.level else None
            for a in node.names:
                if a.name != "*":
                    pairs.append((a.asname or a.name, f"{real}.{a.name}" if real else None))
                elif real and real.split(".")[0] in _GUARDED:
                    stars.append(real)
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bound.add(node.id)
        elif isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
            bound.add(node.name)
        elif isinstance(node, ast.arg):
            bound.add(node.arg)
        elif isinstance(node, ast.ExceptHandler | ast.MatchAs | ast.MatchStar) and node.name:
            bound.add(node.name)
        for local, dotted in pairs:
            if dotted is None or names.setdefault(local, dotted) != dotted:
                bound.add(local)
    loaded = {n.id for n in ast.walk(module) if isinstance(n, ast.Name)} - set(names)
    for star in stars:
        for name in loaded - set(dir(builtins)):
            names[name] = f"?{star}.{name}" if len(stars) > 1 else f"{star}.{name}"
    for node in ast.walk(module):
        if isinstance(node, ast.Assign | ast.AnnAssign | ast.NamedExpr) and node.value is not None:
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            dotted = qualname(node.value, plain(names))
            if dotted and dotted.split(".")[0] in _GUARDED | set(plain(names).values()):
                names.update({t.id: dotted for t in targets if isinstance(t, ast.Name)})
                bound.update(t.id for t in targets if isinstance(t, ast.Name))
    for name in bound & (set(names) | _GUARDED):
        names[name] = "?" + names.get(name, name).lstrip("?")
    return names


def plain(aliases: dict[str, str]) -> dict[str, str]:
    """The aliases with the ``?`` marks dropped: what each name names if it is not rebound."""
    return {local: dotted.lstrip("?") for local, dotted in aliases.items()}


def through_rebound(node: ast.AST, aliases: dict[str, str]) -> bool:
    """``node`` reaches something through a rebound name (see :func:`import_aliases`)."""
    names = (n.id for n in ast.walk(node) if isinstance(n, ast.Name))
    return any(aliases.get(name, "").startswith("?") for name in names)


def qualname(node: ast.AST | None, aliases: dict[str, str]) -> str | None:
    """Dotted name of a Name / Attribute chain (``getattr(x, 'text')`` counts as ``x.text``) with
    import renames undone, ``?`` marks kept; None otherwise."""
    parts = []
    while True:
        if isinstance(node, ast.Attribute):
            parts.append(node.attr)
            node = node.value
        elif isinstance(node, ast.Call) and _getattr(node):
            parts.append(_text(node.args[1]) or "")
            node = node.args[0]
        else:
            break
    if not isinstance(node, ast.Name):
        return None
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def _getattr(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "getattr"
        and len(node.args) >= 2
        and _text(node.args[1]) is not None
    )


def _text(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, bytes):
        return node.value.decode("latin-1")  # os.environb
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def env_writes(node: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    """``(key, value)`` pairs a statement or call writes to a process environment (stores,
    ``update`` / ``setdefault`` / ``__ior__``, ``putenv``, ``setenv`` / ``setitem``,
    ``patch.dict``, and the ``env`` of a runner, ``exec*e`` / ``spawn*e``, ``posix_spawn``).
    A None key means unseen: a variable key, a ``*`` / ``**`` spread, a target that is not a
    plain store, ``os.environ`` handed to an unknown call, a rebound name."""
    pairs = _env_writes(node, plain(aliases))
    return [UNSEEN] if pairs and through_rebound(node, aliases) else pairs


def _env_writes(node: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    if isinstance(node, ast.Assign | ast.AugAssign | ast.AnnAssign) and node.value is not None:
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        pairs: list[Pair] = []
        for t in targets:
            if isinstance(t, ast.Subscript) and _environ(t.value, aliases):
                pairs.append((_text(t.slice), node.value))
            elif _environ(t, aliases):
                pairs += _mapping(node.value, aliases)
            elif _reaches(t, aliases):
                pairs.append(UNSEEN)
        return pairs
    if isinstance(node, ast.For | ast.AsyncFor | ast.comprehension | ast.withitem):
        target = node.optional_vars if isinstance(node, ast.withitem) else node.target
        return [UNSEEN] if target is not None and _reaches(target, aliases) else []
    if not isinstance(node, ast.Call):
        return []
    name = qualname(node.func, aliases) or ""
    owner, _, verb = name.rpartition(".")
    args = node.args
    if owner == "dict" and args and _environ(args[0], aliases):  # dict.update(os.environ, ..)
        owner, args = qualname(args[0], aliases) or "", args[1:]
    first = args[0] if args else None
    pad = [*args, None, None, None]
    if (owner in _ENVIRON and verb in ("setdefault", "__setitem__")) or verb in (
        "setenv",
        "putenv",
    ):
        return [(_text(pad[0]), pad[1])]
    if verb == "setitem" and first is not None and _environ(first, aliases):
        return [(_text(pad[1]), pad[2])]
    in_dict = next((k.value for k in node.keywords if k.arg == "in_dict"), None)
    patch = name.endswith("patch.dict") and _environ(in_dict or first, aliases)
    if (owner in _ENVIRON and verb in ("update", "__ior__")) or patch:
        given = args[(0 if in_dict else 1) :] if patch else args
        skip = ("clear", "values", "in_dict") if patch else ()
        given += [k.value for k in node.keywords if patch and k.arg == "values"]
        keywords = [(k.arg, k.value) for k in node.keywords if k.arg not in skip]
        return [pair for arg in given for pair in _mapping(arg, aliases)] + keywords
    if name in _RUNNERS or _EXECS.fullmatch(name):
        return _launch_env(node, name, aliases)
    if name in _READERS or _getattr(node):
        return []
    handed = [*args, *(k.value for k in node.keywords)]
    if any(qualname(a, aliases) in _HANDED or _text(a) in _ENVIRON for a in handed):
        return [UNSEEN]
    return []


def environ_escapes(module: ast.AST, aliases: dict[str, str]) -> list[ast.AST]:
    """Nodes where the environment is taken in a way that is neither a known read nor a known
    write (see the module docstring), so a later use of it cannot be followed."""
    parents = {c: p for p in ast.walk(module) for c in ast.iter_child_nodes(p)}
    plain_aliases = plain(aliases)
    found = (n for n in ast.walk(module) if isinstance(n, ast.Name | ast.Attribute | ast.Call))
    found = (n for n in found if qualname(n, plain_aliases) in _ENVIRON)
    return [n for n in found if not _known_use(n, parents, plain_aliases)]


def _known_use(n: ast.AST, parents: dict, aliases: dict[str, str]) -> bool:
    p = parents.get(n)
    if isinstance(p, ast.Attribute):
        call = parents.get(p)
        return isinstance(call, ast.Call) and call.func is p and p.attr in _METHODS
    if isinstance(p, ast.keyword):
        return p.arg is None or _arg_known(parents[p], n, aliases)
    if isinstance(p, ast.Call):
        return p.func is not n and _arg_known(p, n, aliases)
    if isinstance(p, ast.Assign):
        return n in p.targets
    if isinstance(p, ast.AugAssign | ast.AnnAssign):
        return p.target is n
    if isinstance(p, ast.Dict):
        return any(k is None and v is n for k, v in zip(p.keys, p.values, strict=True))
    if isinstance(p, ast.Subscript):
        return p.value is n
    if isinstance(p, ast.For | ast.AsyncFor | ast.comprehension):
        return p.iter is n
    tested = getattr(p, "test", None) is n  # if / while / assert / x if os.environ else y
    return tested or isinstance(
        p, ast.Compare | ast.Expr | ast.BinOp | ast.Starred | ast.FormattedValue
    )


def _arg_known(call: ast.Call, n: ast.AST, aliases: dict[str, str]) -> bool:
    name = qualname(call.func, aliases) or ""
    if name in _READERS or name in _RUNNERS or _EXECS.fullmatch(name):
        return True
    first = call.args[0] if call.args else None
    return first is n and (name.startswith("dict.") or name.endswith(("setitem", "patch.dict")))


def module_env_writes(module: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    """All pairs ``module`` writes plus one unseen pair per :func:`environ_escapes`."""
    pairs = [pair for node in ast.walk(module) for pair in env_writes(node, aliases)]
    return pairs + [UNSEEN for _ in environ_escapes(module, aliases)]


def _launch_env(node: ast.Call, name: str, aliases: dict[str, str]) -> list[Pair]:
    if any(k.arg is None for k in node.keywords) or any(
        isinstance(a, ast.Starred) for a in node.args
    ):
        return [UNSEEN]
    given = [k.value for k in node.keywords if k.arg == "env"]
    launcher = _EXECS.fullmatch(name)
    if name.startswith("subprocess."):
        given += node.args[10:11]  # Popen(args, bufsize, ..., cwd, env)
    elif launcher and launcher[1] == "posix_spawn":
        given += node.args[2:3]
    elif launcher and launcher[2].endswith("e"):
        given += node.args[-1:]
    return [pair for value in given for pair in _mapping(value, aliases)]


def _environ(node: ast.AST | None, aliases: dict[str, str]) -> bool:
    return qualname(node, aliases) in _ENVIRON or _text(node) in _ENVIRON


def _reaches(target: ast.AST, aliases: dict[str, str]) -> bool:
    parts = (n for n in ast.walk(target) if isinstance(n, ast.Name | ast.Attribute | ast.Call))
    return any(_environ(n, aliases) for n in parts)


def _mapping(node: ast.expr, aliases: dict[str, str]) -> list[Pair]:
    """Entries of a mapping that is written to an environment; ``os.environ`` itself adds none."""
    if isinstance(node, ast.Constant) and node.value is None:
        return []
    if isinstance(node, ast.Dict):
        pairs = zip(node.keys, node.values, strict=True)
        return [
            p for k, v in pairs for p in (_mapping(v, aliases) if k is None else [(_text(k), v)])
        ]
    called = qualname(node.func, aliases) if isinstance(node, ast.Call) else None
    if isinstance(node, ast.Call) and called == "dict":
        keywords = [(k.arg, k.value) for k in node.keywords]
        return [pair for arg in node.args for pair in _mapping(arg, aliases)] + keywords
    if called == "os.environ.copy" or qualname(node, aliases) in _ENVIRON:
        return []
    return [UNSEEN]


def command_argv(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Words of the command a subprocess / ``session.run`` / ``os.system`` call really runs: text
    for a constant word, None for any other; ``[None]`` when the command cannot be seen at all.
    None when the call runs no command."""
    name = qualname(node.func, aliases) or ""
    if name not in _RUNNERS and name not in _SHELLS:
        return None
    shell = name in _SHELLS or any(
        k.arg == "shell" and not (isinstance(k.value, ast.Constant) and not k.value.value)
        for k in node.keywords
    )
    first = node.args[0] if node.args else None
    if name.startswith("session."):
        words: list[ast.expr] = list(node.args)
    elif isinstance(first, ast.List | ast.Tuple):
        words = list(first.elts)
    elif first is not None and _text(first) is not None:
        words, shell = [first], True
    else:
        return [None]
    return _split([_text(w) for w in words], shell)


def _split(words: list[str | None], shell: bool) -> list[str | None]:
    if not shell:
        return words
    try:
        return [part for w in words for part in ([None] if w is None else shlex.split(w))]
    except ValueError:
        return [None]


def argv_pytest_args(words: list[str | None]) -> list[str | None] | None:
    """Arguments pytest gets when ``words`` (a command's argv) run it, else None."""
    for i, word in enumerate(words):
        if word is not None and word.rsplit("/", 1)[-1] in ("pytest", "py.test"):
            return words[i + 1 :]
    return None


def pytest_args(node: ast.Call, aliases: dict[str, str]) -> list[str | None] | None:
    """Arguments a call really passes to pytest: ``pytest.main(...)``, or a command whose word is
    ``pytest`` / ``py.test`` (also after ``-m``). Same None rules as :func:`command_argv`."""
    if qualname(node.func, aliases) == "pytest.main":
        given = [*node.args[:1], *(k.value for k in node.keywords if k.arg == "args")]
        if not given:
            return []
        if isinstance(given[0], ast.List | ast.Tuple):
            return [_text(e) for e in given[0].elts]
        return _split([_text(given[0])], True)
    argv = command_argv(node, aliases)
    if argv is None or argv == [None]:
        return argv
    return argv_pytest_args(argv)


def module_pytest_runs(module: ast.AST, aliases: dict[str, str]) -> list[list[str | None]]:
    """The arguments of every pytest run ``module`` makes (see :func:`pytest_args`)."""
    calls = (n for n in ast.walk(module) if isinstance(n, ast.Call))
    return [args for n in calls if (args := pytest_args(n, aliases)) is not None]

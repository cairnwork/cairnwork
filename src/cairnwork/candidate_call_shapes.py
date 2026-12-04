"""#2045 shared shape check, part 2: environment writes (a consumer calls ``module_env_writes``;
a ``(None, None)`` pair means *unseen*):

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

_ENVIRON = frozenset(
    {"os.environ", "os.environb", "session.env", "session.virtualenv.env"}  # session: nox's
)
_RUNNERS = {f"subprocess.{f}" for f in ("run", "Popen", "call", "check_call", "check_output")}
_RUNNERS |= {"session.run", "session.run_install", "session.install", "session.run_always"}
_RUNNERS |= {"session.conda_install"}
_RUNNERS |= {f"asyncio.create_subprocess_{f}" for f in ("exec", "shell")}
_LOOP_LAUNCH = frozenset({"subprocess_exec", "subprocess_shell"})  # loop.subprocess_*, any owner
_EXECS = re.compile(r"os\.(exec|spawn|posix_spawn)(\w*)")
_GUARDED = frozenset(
    {"os", "sys", "site", "subprocess", "pytest", "_pytest", "runpy", "asyncio", "posix", "nt"}
    | {"ctypes", "cffi"}
)
_OS_NAMES = frozenset({"os", "_os", "posix", "nt"})  # modules that hold the same environ
_NATIVE = frozenset({"ctypes", "cffi"})  # native code can setenv without a Python name
_DYNAMIC = frozenset(  # code and module lookups the reader cannot follow
    {"vars", "globals", "exec", "eval", "compile"}
    | {f"builtins.{f}" for f in ("vars", "globals", "exec", "eval", "compile")}
)
_READERS = {"dict", "len", "list", "sorted", "set", "tuple", "print", "repr", "str"}
_METHODS = {"get", "copy", "items", "keys", "values", "update", "setdefault", "pop", "clear"}
_METHODS |= {"__getitem__", "__setitem__", "__delitem__", "__contains__", "__ior__", "popitem"}
_HANDED = _ENVIRON | {"os", "os.putenv", "posix", "posix.putenv"}  # handed to an unknown call
_SESSIONS = "#session"  # alias key: the first parameter names of the module's functions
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
    for name in loaded - set(dir(builtins)) if stars else ():
        hits = [f"{star}.{name}" for star in stars]
        # several stars: the name may be any of them, so the environment one, marked
        names[name] = (
            "?" + next((h for h in hits if h in _ENVIRON), hits[-1]) if len(hits) > 1 else hits[0]
        )
    funcs = [f for f in ast.walk(module) if isinstance(f, ast.FunctionDef | ast.AsyncFunctionDef)]
    sessions = {f.args.args[0].arg for f in funcs if f.args.args}
    if sessions:
        names[_SESSIONS] = " ".join(sorted(sessions))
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
    # a function's first parameter is the nox session (any name): ``nx.env``, ``sess.run``
    sessions = aliases.get(_SESSIONS, "").split()
    head = (
        "session"
        if node.id in sessions and node.id not in aliases
        else aliases.get(node.id, node.id)
    )
    return _collapse(".".join([head, *reversed(parts)]))


def _collapse(dotted: str) -> str:
    """``posixpath.os.environ``, ``posix.environ``, ``tempfile._os.environ`` are ``os.environ``:
    any module that holds the same environment, reached by its own name."""
    segs = dotted.split(".")
    for i in range(len(segs) - 1):
        if segs[i] in _OS_NAMES and segs[i + 1] in ("environ", "environb", "putenv"):
            return ".".join(["os", *segs[i + 1 :]])
    return dotted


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
            elif isinstance(t, ast.Subscript) and _tox_store(t.value):
                pairs.append(UNSEEN)
            elif _reaches(t, aliases):
                pairs.append(UNSEEN)
        return pairs
    if isinstance(node, ast.For | ast.AsyncFor | ast.comprehension | ast.withitem):
        target = node.optional_vars if isinstance(node, ast.withitem) else node.target
        return [UNSEEN] if target is not None and _reaches(target, aliases) else []
    if not isinstance(node, ast.Call):
        return []
    if isinstance(node.func, ast.Attribute) and node.func.attr == "setenv":
        if not isinstance(node.func.value, ast.Name):  # a fixture result, a context chain: unseen
            return [UNSEEN]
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
    loop = isinstance(node.func, ast.Attribute) and node.func.attr in _LOOP_LAUNCH
    if name in _RUNNERS or _EXECS.fullmatch(name) or loop:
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
    return [n for n in found if _escape(n, parents, plain_aliases)]


def _escape(n: ast.AST, parents: dict, aliases: dict[str, str]) -> bool:
    if qualname(n, aliases) in _ENVIRON:
        return not _known_use(n, parents, aliases)
    return _dynamic(n, parents, aliases) or _by_value(n, parents, aliases)


def _dynamic(n: ast.AST, parents: dict, aliases: dict[str, str]) -> bool:
    """A route to a guarded module, a launcher or native code the reader does not follow:
    ``__dict__``, ``vars`` / ``globals`` / ``exec`` / ``eval`` / ``compile``,
    ``sys.modules[...]`` or ``sys.modules.x``, ``__import__`` / ``import_module`` of a computed
    or guarded name, ``getattr`` with a computed name on a guarded object, and ``ctypes`` names."""
    if isinstance(n, ast.Attribute) and n.attr == "__dict__":
        return True
    if isinstance(n, ast.Name) and (qualname(n, aliases) or "").split(".")[0] in _NATIVE:
        return True
    if isinstance(n, ast.Attribute) and qualname(n, aliases) == "sys.modules":
        p = parents.get(n)
        if isinstance(p, ast.Attribute):
            return True
        return isinstance(p, ast.Subscript) and p.value is n and _computed_or_guarded(p.slice)
    if not isinstance(n, ast.Call):
        return False
    name = qualname(n.func, aliases) or ""
    first = n.args[0] if n.args else None
    if name in _DYNAMIC:
        return True
    if name.rsplit(".", 1)[-1] in ("__import__", "import_module"):
        return first is None or _computed_or_guarded(first)
    if name == "getattr" and len(n.args) >= 2 and _text(n.args[1]) is None:
        return (qualname(first, aliases) or "").split(".")[0] in _GUARDED
    return False


def _computed_or_guarded(node: ast.AST) -> bool:
    text = _text(node)
    return text is None or text.split(".")[0] in _GUARDED


def _tox_store(node: ast.AST) -> bool:
    """tox / nox configuration stores: ``x.setenv[...]`` and ``conf['set_env'][...]``."""
    if isinstance(node, ast.Attribute):
        return node.attr == "setenv"
    return isinstance(node, ast.Subscript) and _text(node.slice) in ("set_env", "setenv")


def _by_value(n: ast.AST, parents: dict, aliases: dict[str, str]) -> bool:
    """A runner, an exec or a bare guarded ``os`` taken as a value (a partial, a thread target, a
    list item, a base class, a call argument): it may be called later, so it is unseen."""
    p = parents.get(n)
    if (isinstance(p, ast.Call) and p.func is n) or (isinstance(p, ast.Attribute) and p.value is n):
        return False
    name = qualname(n, aliases) or ""
    return name in _RUNNERS or bool(_EXECS.fullmatch(name)) or name in _OS_NAMES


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

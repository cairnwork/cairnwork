"""#2045 shared shape check, part 2: environment writes in a Python source."""

from __future__ import annotations

import ast

_ENVIRON = frozenset({"os.environ", "session.env"})  # session: the nox session argument
_RUNNERS = {f"subprocess.{f}" for f in ("run", "Popen", "call", "check_call", "check_output")}
_RUNNERS |= {"session.run", "session.run_install", "session.install"}
Pair = tuple[str | None, ast.expr | None]


def import_aliases(module: ast.AST) -> dict[str, str]:
    """Local name to dotted name for each import (``import os as o`` gives ``o: os``)."""
    names: dict[str, str] = {}
    for node in ast.walk(module):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".")[0]
                names[a.asname or top] = a.name if a.asname else top
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for a in node.names:
                names[a.asname or a.name] = f"{node.module}.{a.name}"
    return names


def qualname(node: ast.AST, aliases: dict[str, str]) -> str | None:
    """Dotted name of a Name / Attribute chain with import renames undone; None otherwise."""
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if not isinstance(node, ast.Name):
        return None
    return ".".join([aliases.get(node.id, node.id), *reversed(parts)])


def _text(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def env_writes(node: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    """``(key, value)`` pairs a statement or call writes to a process environment: stores into
    ``os.environ`` / nox ``session.env``, their ``update`` / ``setdefault``, ``os.putenv``,
    ``monkeypatch.setenv``, and ``env=`` of a subprocess or ``session.run``. A None key means the
    content cannot be seen (``update(variable)``, ``env=variable``, ``**spread``)."""
    if isinstance(node, ast.Assign | ast.AugAssign):
        targets = node.targets if isinstance(node, ast.Assign) else [node.target]
        return [
            (_text(t.slice), node.value)
            for t in targets
            if isinstance(t, ast.Subscript) and qualname(t.value, aliases) in _ENVIRON
        ]
    if not isinstance(node, ast.Call):
        return []
    name = qualname(node.func, aliases) or ""
    owner, _, verb = name.rpartition(".")
    setter = owner in _ENVIRON and verb in ("setdefault", "__setitem__")
    if setter or name == "os.putenv" or verb == "setenv":
        args = [*node.args, None, None]
        return [(_text(args[0]), args[1])]
    if owner in _ENVIRON and verb == "update":
        keywords = [(k.arg, k.value) for k in node.keywords]
        return [pair for arg in node.args for pair in _mapping(arg, aliases)] + keywords
    if name in _RUNNERS or name.startswith(("os.exec", "os.spawn")):
        return [
            pair for k in node.keywords if k.arg == "env" for pair in _mapping(k.value, aliases)
        ]
    return []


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
    return [(None, None)]


def environ_escapes(module: ast.AST, aliases: dict[str, str]) -> list[ast.AST]:
    return []


def module_env_writes(module: ast.AST, aliases: dict[str, str]) -> list[Pair]:
    return [pair for node in ast.walk(module) for pair in env_writes(node, aliases)]

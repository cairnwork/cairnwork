"""What a deferred test file binds: program-order snapshots for same-file class aliases, and
which names an import may be exempt under (cw#2223)."""

from __future__ import annotations

import ast
import builtins
import re
from collections.abc import Container

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_HELPERS = {"fastapi.testclient": "TestClient", "starlette.testclient": "TestClient",
            "_pytest.reports": "TestReport", "pytest": "TestReport"}  # fmt: skip


def class_aliases(body: list[ast.stmt]) -> dict[int, dict[str, str]]:
    """Snapshot unambiguous class aliases immediately before each class statement."""
    aliases: dict[str, str] = {}
    snapshots: dict[int, dict[str, str]] = {}
    classes: set[str] = set()
    for item in body:
        if isinstance(item, ast.ClassDef):
            snapshots[id(item)] = aliases.copy()
            classes.add(item.name)
            aliases[item.name] = item.name
        elif isinstance(item, ast.Assign) and len(item.targets) == 1:
            target, value = item.targets[0], item.value
            if isinstance(target, ast.Name) and isinstance(value, ast.Name):
                source = aliases.get(value.id, value.id)
                if source in classes:
                    aliases[target.id] = source
                else:
                    aliases.pop(target.id, None)
            else:
                for name in _target_names(item.targets[0]):
                    aliases.pop(name, None)
        elif isinstance(item, (ast.AnnAssign, ast.AugAssign)):
            for name in _target_names(item.target):
                aliases.pop(name, None)
        elif not isinstance(item, (_DEFS, ast.Import, ast.ImportFrom)):
            for child in ast.walk(item):
                if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Store):
                    aliases.pop(child.id, None)
    return snapshots


def _target_names(target: ast.AST) -> set[str]:
    return {node.id for node in ast.walk(target) if isinstance(node, ast.Name)}


def imported_only(tree: ast.Module) -> frozenset[str]:
    """Top-level names bound by an import and by nothing else in the file (#1833).

    Such a base is taken to be an external class, not an earlier class of this file (a circular
    self-import or a runtime rebind is the residual). A star import hides which names it binds,
    so then nothing is claimed."""
    imported: set[str] = set()
    for stmt in tree.body:
        if isinstance(stmt, (ast.Import, ast.ImportFrom)):
            imported.update((a.asname or a.name).split(".")[0] for a in stmt.names)
    rebound = _rebound(tree)
    return frozenset() if rebound is None else frozenset(imported - rebound)


def outside_bases(tree: ast.Module) -> tuple[bool, frozenset[str]]:
    """``object_is_builtin``, and the names that, as a base, are no class of this file:
    ``imported_only`` and the builtins nothing in the file binds (#2330; none when a star import
    hides what is bound). A test class on such a base that pytest does not collect is refused
    later: the base run or the verification run has no record of its tests."""
    rebound, plain = _rebound(tree), object_is_builtin(tree)
    if rebound is None:
        return plain, frozenset()
    return plain, imported_only(tree) | (frozenset(dir(builtins)) - rebound - _imported(tree))


def _imported(tree: ast.Module) -> set[str]:
    nodes = (n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)))
    return {(a.asname or a.name).split(".")[0] for n in nodes for a in n.names}


_NAMESPACE = frozenset(("globals", "locals", "vars", "exec", "eval", "setattr", "builtins",
                        "__builtins__", "__import__", "__dict__", "modules", "__globals__",
                        "f_globals", "f_locals", "import_module"))  # fmt: skip


def object_is_builtin(tree: ast.Module) -> bool:
    """Nothing in the file binds ``object``, writes an attribute or passes an argument of that
    name or has it in a string (docstrings aside), and nothing in it names, also as a string, a
    way to write a namespace at run time, so as a base it is the builtin (#2215)."""
    docs = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, ast.keyword) and node.arg == "object":
            return False
        if isinstance(node, ast.Constant) and id(node) not in docs:
            if re.search(r"\bobject\b", str(node.value)):
                return False
        name = getattr(node, "id", getattr(node, "attr", getattr(node, "name", None)))
        if isinstance(node, ast.Constant):
            name = node.value
        if isinstance(name, str) and name.split(".")[0] in _NAMESPACE:
            return False
        if isinstance(node, ast.Attribute) and node.attr == "object":
            if isinstance(node.ctx, (ast.Store, ast.Del)):
                return False
    rebound = _rebound(tree)
    imports = (n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom)))
    return (
        rebound is not None
        and "object" not in rebound
        and not any(
            (a.asname or a.name).split(".")[0] == "object" for n in imports for a in n.names
        )
    )


def _rebound(tree: ast.Module) -> set[str] | None:
    """Names bound at any depth by something but an import; None with a star import."""
    rebound: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
            return None  # at any depth: an ``if`` or ``try`` around it binds as well
        if isinstance(node, _DEFS):
            rebound.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            rebound.add(node.id)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            rebound.update(node.names)
        elif isinstance(node, ast.ExceptHandler) and node.name:
            rebound.add(node.name)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            rebound.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            rebound.add(node.rest)
    return rebound


def exempt_names(node: ast.ImportFrom, local: Container[str] | None) -> set[str]:
    """The names this import may bind without counting as a test: ``TestCase`` and the module's
    ``_HELPERS`` class, for an absolute import of a module the tree cannot shadow (``local``)."""
    module = node.module or ""
    if local is None or node.level or module.split(".", 1)[0] in local:
        return set()
    return {"TestCase", _HELPERS.get(module, "TestCase")}


def bound_otherwise(tree: ast.Module, local: Container[str] | None) -> set[str]:
    """Names the file binds, at any depth, by anything but an exempt import under its own name:
    such a name is never exempt. With a star import that is every name that could be. A trusted
    module's other class imported as ``TestCase`` counts only beside an own-name import of it."""
    rebound = _rebound(tree)
    if rebound is None:
        return {"TestCase", *_HELPERS.values()}
    own: set[str] = set()
    aliased: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            trusted = exempt_names(node, local) if isinstance(node, ast.ImportFrom) else set()
            for alias in node.names:
                name = (alias.asname or alias.name).split(".")[0]
                if name in trusted and name == alias.name:
                    own.add(name)
                elif name in trusted and name == "TestCase":
                    aliased.add(name)
                else:
                    rebound.add(name)
    return rebound | (own & aliased)

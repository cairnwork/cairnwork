"""Names a function binds as its own parameters, for ``sys_path_scan`` (#1941).

An imported module and a parameter can share a name (``import stat`` and ``def __init__(self,
stat)``). Reading the parameter is reading whatever the caller passed, not the module, and a
caller that passes the real module names it, which the scan flags at that line. ``param_reads``
returns the ids of the ``Name`` loads that can only be such a parameter. It stays narrow on
purpose: a name that is bound again anywhere inside the function (assignment, ``del``, walrus,
``for``, ``with``, ``except``, ``import``, ``def``, ``class``, ``match``, ``global``,
``nonlocal``) is not exempt at all, and defaults, annotations and decorators are read in the
enclosing scope, so they are never exempt.
"""

from __future__ import annotations

import ast
from collections.abc import Collection, Sequence

_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)


def param_reads(tree: ast.AST, never: Collection[str] = ()) -> set[int]:
    """ids of ``Name`` loads, in a function body, of a name that is one of its enclosing
    functions' parameters and is never bound again inside that function. A parameter spelled
    like a name in ``never`` (the import-sensitive names) is not exempt: the code that calls the
    function may pass that very module in, and the scan cannot see the caller."""
    found: set[int] = set()
    _visit(tree, frozenset(), found, frozenset(never))
    return found


def _visit(root: ast.AST, bound: frozenset[str], found: set[int], never: frozenset[str]) -> None:
    """Walk with an explicit stack: a deeply nested source must not hit the recursion limit."""
    stack: list[tuple[ast.AST, frozenset[str]]] = [(root, bound)]
    while stack:
        node, bound = stack.pop()
        if isinstance(node, _FUNCTIONS):
            outer = [node.args.defaults, node.args.kw_defaults, _annotations(node)]
            outer.append(getattr(node, "decorator_list", []))
            stack.extend((sub, bound) for part in outer for sub in part if sub is not None)
            body = node.body if isinstance(node.body, list) else [node.body]
            own = (bound | (_params(node.args) - never)) - _rebound(body)
            stack.extend((stmt, own) for stmt in body)
            continue
        if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in bound:
            found.add(id(node))
        stack.extend((child, bound) for child in ast.iter_child_nodes(node))


def _annotations(node: ast.AST) -> list[ast.expr]:
    args = node.args  # type: ignore[attr-defined]
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    notes = [a.annotation for a in every if a is not None and a.annotation is not None]
    returns = getattr(node, "returns", None)
    return [*notes, returns] if returns is not None else notes


def _params(args: ast.arguments) -> frozenset[str]:
    every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
    return frozenset(a.arg for a in every if a is not None)


def _rebound(body: Sequence[ast.AST]) -> set[str]:
    """Every name something in the function body binds, deletes or declares again."""
    names: set[str] = set()
    for stmt in body:
        for node in ast.walk(stmt):
            if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
                names.add(node.id)
            elif isinstance(node, (ast.Global, ast.Nonlocal)):
                names.update(node.names)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(node.name)
            elif isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
            elif isinstance(node, ast.alias):
                names.add((node.asname or node.name).partition(".")[0])
            elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
                names.add(node.name)
            elif isinstance(node, ast.MatchMapping) and node.rest:
                names.add(node.rest)
            elif isinstance(node, _FUNCTIONS):
                names.update(_params(node.args))  # an inner function re-using the name
    return names

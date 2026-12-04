"""Identifier rules for the doctest launch gate (#2044, replaces the #2048 enumeration).

Earlier rounds listed the ways a ``pytest_*`` hook name can be bound (def, assign, import alias,
walrus, match capture, module ``__getattr__`` ...) and each review found the next form. These rules
do not look at the binding form. ``identifiers`` yields EVERY identifier of an AST: each ``str``
or list-of-``str`` field of every node that is not a ``Constant`` (``type_comment`` and ``kind``
aside), NFKC-normalized, a dotted import name split on ``.``. A new syntax still has to write the
name, so it still shows up. The rules read those identifiers together with the node that holds
them, for every ``.py`` file of the tree:

T1  A dunder identifier is allowed only as a load of ``__name__`` and the like (``_LOAD_OK``), as
    ``super().__x__``, as ``from __future__``, as a ``def`` or assignment target directly in a
    class body, or as a store of ``__all__``, ``__version__``, ``__author__`` or ``__test__`` at
    module level (``__tracebackhide__`` anywhere). A module-level ``__getattr__`` or ``__dir__``
    in any form therefore fails, because module level is not a class body.
T2  No ``pytest_`` identifier (start-up code such as conftest.py is refused before these rules
    run, candidate_doctest_signal.py rule 3).
T3  No identifier that holds ``doctest``. T4 No ``_pytest*`` or ``pluggy`` name.

Capability ceiling: a library state change made by an ordinary method call that names nothing
above (``codecs.register``, ``warnings.filterwarnings``); installed plugins, ``PYTEST_ADDOPTS``
and other environment; code written to disk at run time and imported later; an object injected
through ``doctest_namespace``. False refusals: any file with a ``doctest``, ``_pytest``,
``pluggy`` or ``pytest_`` identifier or a dunder outside the list. The price is the refusal of a
stdlib-named file next to such code.
"""

from __future__ import annotations

import ast
import unicodedata
from collections.abc import Iterator

_SKIP_FIELDS = frozenset({"type_comment", "kind"})
_LOAD_OK = frozenset(
    "__name__ __qualname__ __module__ __doc__ __file__ __version__ __all__ __wrapped__ "
    "__class__".split()
)
_MODULE_STORE = frozenset("__all__ __version__ __author__ __tracebackhide__ __test__".split())
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCS, ast.ClassDef, ast.Lambda)
_ASSIGNS = (ast.Assign, ast.AnnAssign, ast.AugAssign)


def parents_of(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def identifiers(tree: ast.AST) -> Iterator[tuple[str, ast.AST, str]]:
    """Every identifier string of ``tree`` with the node and the field that hold it."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            continue
        for field, value in ast.iter_fields(node):
            if field in _SKIP_FIELDS:
                continue
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str):
                    for part in item.split("."):  # an import name may be dotted
                        yield unicodedata.normalize("NFKC", part), node, field


def tree_unsafe(tree: ast.AST) -> bool:
    """T1-T4 for one Python file."""
    parents = parents_of(tree)
    for ident, node, field in identifiers(tree):
        if len(ident) > 4 and ident.startswith("__") and ident.endswith("__"):
            if not _dunder_allowed(ident, node, field, parents):
                return True
        folded = ident.casefold()
        if "doctest" in folded or ident.startswith(("_pytest", "pytest_")) or ident == "pluggy":
            return True
    return False


def _dunder_allowed(ident: str, node: ast.AST, field: str, parents: dict) -> bool:
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load):
            return ident in _LOAD_OK
        return isinstance(node.ctx, ast.Store) and _store_ok(ident, node, parents)
    if isinstance(node, ast.Attribute):
        return isinstance(node.ctx, ast.Load) and (ident in _LOAD_OK or _on_super(node))
    if isinstance(node, ast.ImportFrom):
        return field == "module" and ident == "__future__"
    if isinstance(node, _FUNCS):
        return field == "name" and isinstance(parents.get(id(node)), ast.ClassDef)
    return False


def _on_super(node: ast.Attribute) -> bool:
    call = node.value
    return (
        isinstance(call, ast.Call) and isinstance(call.func, ast.Name) and call.func.id == "super"
    )


def _store_ok(ident: str, node: ast.Name, parents: dict) -> bool:
    if ident == "__tracebackhide__":
        return True
    statement = parents.get(id(node))
    if isinstance(statement, _ASSIGNS) and isinstance(parents.get(id(statement)), ast.ClassDef):
        return True  # ``__slots__ = ...`` directly in a class body
    if ident not in _MODULE_STORE:
        return False
    scope = parents.get(id(node))
    while scope is not None and not isinstance(scope, _SCOPES):
        scope = parents.get(id(scope))
    return scope is None

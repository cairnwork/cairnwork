"""One rule for computed ``__doc__`` / ``__test__`` values (#2072, round 3).

A doctest body reaches pytest through any store to ``__doc__`` or ``__test__``. A store is a
signal unless it is a plain string (for ``__test__`` also a dict of plain strings): whatever the
statement shape, a store with a value that is not a plain string, a store whose value cannot be
judged (unpacking, loop or ``with`` targets, ``del``, augmented assignment), a method call on
``__test__`` with a computed argument, and a ``'__doc__'`` / ``'__test__'`` key or keyword with a
computed value all count. Plain reads of ``.__doc__`` stay allowed. ``__doc__: str`` with no value
binds nothing and is allowed.
"""

from __future__ import annotations

import ast

_DOC_NAMES = frozenset({"__doc__", "__test__"})


def doc_store_signal(tree: ast.AST) -> bool:
    """Whether the parsed module stores or passes a computed ``__doc__``/``__test__`` value."""
    safe: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if _literal(node.value, _allows_dict(target)):
                    safe.add(id(target))
        elif isinstance(node, ast.NamedExpr):
            if _literal(node.value, _allows_dict(node.target)):
                safe.add(id(node.target))
        elif isinstance(node, ast.AnnAssign):
            if node.value is None:  # a bare annotation binds nothing
                safe.add(id(node.target))
            elif _literal(node.value, _allows_dict(node.target)):
                safe.add(id(node.target))
        elif isinstance(node, ast.Dict):
            for key, value in zip(node.keys, node.values, strict=True):
                if not isinstance(key, ast.Constant) or key.value not in _DOC_NAMES:
                    continue
                if not _literal(value, key.value == "__test__"):
                    return True
        elif isinstance(node, ast.Call):
            if _is_test_receiver(node.func):
                args = [*node.args, *(kw.value for kw in node.keywords)]
                if not all(_literal(arg, True) for arg in args):
                    return True
            for kw in node.keywords:
                if kw.arg in _DOC_NAMES and not _literal(kw.value, kw.arg == "__test__"):
                    return True
    for node in ast.walk(tree):
        if id(node) in safe:
            continue
        if isinstance(node, (ast.Name, ast.Attribute)) and _store_or_del(node):
            if _name_of(node) in _DOC_NAMES:
                return True
        elif isinstance(node, ast.Subscript) and _store_or_del(node):
            if _is_doc_const(node.slice) or _name_of(node.value) in _DOC_NAMES:
                return True
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if node.name in _DOC_NAMES:
                return True
        elif isinstance(node, ast.ExceptHandler) and node.name in _DOC_NAMES:
            return True
        elif isinstance(node, ast.alias) and {node.name, node.asname} & _DOC_NAMES:
            return True
    return False


def _store_or_del(node: ast.AST) -> bool:
    return isinstance(getattr(node, "ctx", None), (ast.Store, ast.Del))


def _name_of(node: ast.AST) -> str | None:
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def _is_doc_const(node: ast.AST | None) -> bool:
    return isinstance(node, ast.Constant) and node.value in _DOC_NAMES


def _is_test_receiver(func: ast.expr) -> bool:
    return isinstance(func, ast.Attribute) and _name_of(func.value) == "__test__"


def _allows_dict(target: ast.expr) -> bool:
    """A dict of plain strings is an accepted value only for ``__test__``."""
    if isinstance(target, ast.Subscript):
        return _name_of(target.value) == "__test__" or (
            isinstance(target.slice, ast.Constant) and target.slice.value == "__test__"
        )
    return _name_of(target) == "__test__"


def _literal(node: ast.expr, allow_dict: bool) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str)
    if allow_dict and isinstance(node, ast.Dict):
        return all(
            isinstance(key, ast.Constant) and isinstance(key.value, str) for key in node.keys
        ) and all(_literal(value, False) for value in node.values)
    return False

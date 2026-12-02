"""G5 of cairnwork#1941 (R8): ``from importlib.metadata import version`` is not import machinery.

Only one import statement is exempt, and only in this exact shape: an absolute ``ImportFrom`` of
``importlib.metadata`` with no star, whose names are ``version`` or ``PackageNotFoundError``, and
whose asnames (if any) are not a machinery word (``hit``), not ``importlib`` or ``sys``, and not
private (leading underscore). Every other statement keeps the word scan."""

from __future__ import annotations

import ast
from collections.abc import Callable

_VERSION_NAMES = frozenset({"version", "PackageNotFoundError"})
_SENSITIVE_ASNAMES = frozenset({"importlib", "sys"})


def version_import(node: ast.AST, hit: Callable[[ast.AST], bool]) -> bool:
    """True when ``node`` is the allowed version-read import; ``hit`` is the machinery word test."""
    if not (
        isinstance(node, ast.ImportFrom) and node.module == "importlib.metadata" and node.level == 0
    ):
        return False
    for alias in node.names:
        if alias.name not in _VERSION_NAMES:
            return False
        if alias.asname is None:
            continue
        if alias.asname.startswith("_") or alias.asname in _SENSITIVE_ASNAMES:
            return False
        if hit(ast.Name(id=alias.asname, ctx=ast.Load())):
            return False
    return True

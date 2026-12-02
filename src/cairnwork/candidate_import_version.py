"""G5 of cairnwork#1941 (R8): ``from importlib.metadata import version`` is not import machinery.

Only one import statement is exempt, and only in this exact shape: an absolute ``ImportFrom`` of
``importlib.metadata`` with no star, whose names are ``version`` or ``PackageNotFoundError``, and
whose asnames (if any) are not a machinery word (``hit``), not ``importlib`` or ``sys``, and not
private (leading underscore). Every other statement keeps the word scan."""

from __future__ import annotations

import ast
import copy
from collections.abc import Callable

_VERSION_NAMES = frozenset({"version", "PackageNotFoundError"})
_SENSITIVE_ASNAMES = frozenset(
    {"importlib", "sys", "sys_path", "path", "modules", "os", "open", "find_spec"}
)
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def inert_text(node: ast.AST) -> bool:
    """A bare string statement that doctest cannot run and that is no Python program beyond bare
    constants, so a string executor given all of it runs nothing (#1941)."""
    value = node.value if isinstance(node, ast.Expr) else None
    if not (
        isinstance(value, ast.Constant)
        and isinstance(value.value, str)
        and ">>>" not in value.value
    ):
        return False
    try:
        body = ast.parse(value.value).body
    except (SyntaxError, ValueError):
        return True
    return all(isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) for s in body)


def without_docstring(node: ast.AST) -> ast.AST:
    if not isinstance(node, _DEFS) or not node.body or not inert_text(node.body[0]):
        return node
    own = copy.copy(node)
    own.body = node.body[1:]
    return own


def has_version_import(tree: ast.AST, hit: Callable[[ast.AST], bool]) -> bool:
    """Whether the file contains an import eligible for the narrow version-read exception."""
    return any(version_import(node, hit) for node in ast.walk(tree))


def version_path_conflict(node: ast.AST) -> bool:
    """Keep sys path imports and edits hot beside an otherwise benign version import."""
    for child in ast.walk(node):
        if isinstance(child, ast.Import) and any(alias.name == "sys" for alias in child.names):
            return True
        if isinstance(child, ast.ImportFrom) and child.module == "sys":
            if any(alias.name == "path" for alias in child.names):
                return True
        if isinstance(child, ast.Attribute) and child.attr == "path":
            if isinstance(child.value, ast.Name) and child.value.id == "sys":
                return True
    return False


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
        if alias.asname.startswith("_") or (
            alias.asname != alias.name and alias.asname in _SENSITIVE_ASNAMES
        ):
            return False
        # Run the normal identifier path used for imports so split names such as ``sys_path``
        # receive the same treatment as an import binding.
        if hit(ast.Import(names=[ast.alias(name=alias.asname)])):
            return False
    return True

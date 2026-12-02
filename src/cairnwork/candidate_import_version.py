"""G5 of cairnwork#1941 (R8): ``from importlib.metadata import version`` is not import machinery.

Only one import statement is exempt, and only in this exact shape: an absolute ``ImportFrom`` of
``importlib.metadata`` with no star, whose names are ``version`` or ``PackageNotFoundError``, and
whose asnames (if any) are not a machinery word (``hit``), not ``importlib`` or ``sys``, and not
private (leading underscore). Every other statement keeps the word scan."""

from __future__ import annotations

import ast
import copy
from collections.abc import Callable

from cairnwork.candidate_env_mutation import safe_environment_mutation

_VERSION_NAMES = frozenset({"version", "PackageNotFoundError"})
_SENSITIVE_ASNAMES = frozenset(
    {"importlib", "sys", "sys_path", "path", "modules", "os", "open", "find_spec"}
)
_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def os_references_allowed(tree: ast.AST) -> bool:
    """Limit ``os`` in a serializer file to safe dump joins or allowlisted env calls."""
    blocked_names = {"posix", "nt", "_os", "subprocess", "_posixsubprocess"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "os" and alias.asname is None:
                    continue
                if (
                    alias.name == "os"
                    or alias.name.startswith("os.")
                    or alias.name in blocked_names
                    or alias.name.startswith("subprocess.")
                    or alias.asname
                    in {"os", "_os", "posix", "nt", "subprocess", "_posixsubprocess"}
                ):
                    return False
        if isinstance(node, ast.ImportFrom) and node.level == 0:
            module = node.module or ""
            if module in {"subprocess", "os", "posix", "nt", "os.path"} or any(
                alias.name in {"os", "_os", "posix", "nt"} for alias in node.names
            ):
                return False
        if isinstance(node, ast.Attribute) and node.attr in {"os", "_os"}:
            return False
    parents = {child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)}
    if _has_non_import_os_binding(tree):
        return False
    refs = [n for n in ast.walk(tree) if isinstance(n, ast.Name) and n.id == "os"]
    if not refs:
        return True
    allowed: set[int] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        func = node.func
        if (
            func.attr in {"setenv", "delenv", "putenv", "unsetenv"}
            and isinstance(func.value, ast.Name)
            and func.value.id == "os"
            and safe_environment_mutation(ast.Expr(value=node), tree)
        ):
            allowed.add(id(func.value))
        if (
            func.attr == "join"
            and isinstance(func.value, ast.Attribute)
            and func.value.attr == "path"
            and isinstance(func.value.value, ast.Name)
            and func.value.value.id == "os"
            and _joined_dump_path(node, parents, tree)
        ):
            allowed.add(id(func.value.value))
    return all(id(ref) in allowed for ref in refs)


def _joined_dump_path(join: ast.Call, parents: dict, tree: ast.AST) -> bool:
    if not all(
        isinstance(arg, ast.Name) or (isinstance(arg, ast.Constant) and isinstance(arg.value, str))
        for arg in join.args
    ):
        return False
    opened = parents.get(join)
    if not isinstance(opened, ast.Call) or not _plain_data_open(opened):
        return False
    if not opened.args or opened.args[0] is not join:
        return False
    name = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and node.value is opened and len(node.targets) == 1:
            if isinstance(node.targets[0], ast.Name):
                name = node.targets[0].id
        elif isinstance(node, (ast.With, ast.AsyncWith)):
            name = next(
                (
                    item.optional_vars.id
                    for item in node.items
                    if item.context_expr is opened and isinstance(item.optional_vars, ast.Name)
                ),
                name,
            )
    return name is not None and any(
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id in {"pickle", "marshal"}
        and node.func.attr == "dump"
        and len(node.args) > 1
        and isinstance(node.args[1], ast.Name)
        and node.args[1].id == name
        for node in ast.walk(tree)
    )


def _has_non_import_os_binding(tree: ast.AST) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id == "os" and isinstance(node.ctx, ast.Store):
            return True
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and node.name == "os"
        ):
            return True
        if isinstance(node, ast.arg) and node.arg == "os":
            return True
        if isinstance(node, ast.ExceptHandler) and node.name == "os":
            return True
        if isinstance(node, (ast.Global, ast.Nonlocal)) and "os" in node.names:
            return True
        if isinstance(node, ast.MatchAs) and node.name == "os":
            return True
        if isinstance(node, ast.MatchStar) and node.name == "os":
            return True
        if isinstance(node, ast.MatchMapping) and node.rest == "os":
            return True
    return False


def _plain_data_open(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Name) or node.func.id != "open" or len(node.args) != 2:
        return False
    mode = node.args[1]
    return isinstance(mode, ast.Constant) and mode.value == "wb"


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

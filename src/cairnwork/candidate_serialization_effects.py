"""Fail-closed side-effect checks used with the narrow serializer allowance."""

from __future__ import annotations

import ast
from collections.abc import Callable

_WRITE_CALLS = frozenset(
    {
        "open",
        "write_text",
        "write_bytes",
        "copy",
        "copyfile",
        "copy2",
        "move",
        "replace",
        "rename",
        "remove",
        "unlink",
        "mkdir",
        "rmdir",
        "makedirs",
        "removedirs",
        "symlink",
        "link",
        "truncate",
        "writelines",
    }
)
_HOOKS = frozenset(
    {"__reduce__", "__reduce_ex__", "__getstate__", "__setstate__", "__del__", "__init_subclass__"}
)


def has_side_effect_surface(tree: ast.AST, safe_open: Callable[[ast.Call], bool]) -> bool:
    """Whether source contains file-write calls or serializer lifecycle hooks."""
    for part in ast.walk(tree):
        if isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef)) and part.name in _HOOKS:
            return True
        if not isinstance(part, ast.Call):
            continue
        func = part.func
        name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
        if name == "open":
            if isinstance(func, ast.Name) and safe_open(part):
                continue
            return True
        if name in _WRITE_CALLS or name == "FileIO":
            return True
    return False

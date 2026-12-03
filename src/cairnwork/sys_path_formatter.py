"""Recognize receiver-independent string formatter hooks in changed Python source (#2033).

Any hook-name method in any class, literal ``setattr`` binding, hook attribute assignment,
literal hook key in a ``type`` namespace, partial hook keyword, or ``.vformat`` call is a signal.
This intentionally accepts false refusals for unrelated objects using those names. Computed hook
names and aliased ``setattr`` calls remain unrecognized.
"""

from __future__ import annotations

import ast

FORMATTER_WORDS = frozenset({"Formatter", "_string", "string"})
_HOOK_NAMES = frozenset({"format_field", "convert_field", "get_value", "get_field", "parse"})


def uses_string_formatter(nodes: list[ast.AST]) -> bool:
    """Whether nodes import the stdlib formatter by source, not by a coincidental name."""
    string_names: set[str] = set()
    formatter_imported = False
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "_string":
                    return True
                if alias.name == "string":
                    string_names.add(alias.asname or "string")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "_string":
                return True
            if node.module == "string" and any(
                alias.name in {"Formatter", "*"} for alias in node.names
            ):
                formatter_imported = True
    if formatter_imported:
        return True
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "Formatter"
        and isinstance(node.value, ast.Name)
        and node.value.id in string_names
        for node in nodes
    )


def has_formatter_receiver_signal(data: bytes) -> bool:
    """Match hook binding or ``vformat`` use without needing to identify the receiver."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "vformat":
                return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "type"
            and len(node.args) > 2
            and isinstance(node.args[2], ast.Dict)
            and any(
                isinstance(key, ast.Constant) and key.value in _HOOK_NAMES
                for key in node.args[2].keys
            )
        ):
            return True
        if (
            isinstance(node, ast.Call)
            and (
                isinstance(node.func, ast.Name)
                and node.func.id == "partial"
                or isinstance(node.func, ast.Attribute)
                and node.func.attr == "partial"
            )
            and any(keyword.arg in _HOOK_NAMES for keyword in node.keywords)
        ):
            return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "setattr"
        ):
            if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
                if node.args[1].value in _HOOK_NAMES:
                    return True
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.ctx, ast.Store)
            and node.attr in _HOOK_NAMES
        ):
            return True
        if isinstance(node, ast.ClassDef) and any(
            isinstance(member, (ast.FunctionDef, ast.AsyncFunctionDef))
            and member.name in _HOOK_NAMES
            for member in node.body
        ):
            return True
    return False

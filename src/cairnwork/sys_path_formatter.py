"""Recognize imports of the stdlib string formatter in a parsed source file."""

from __future__ import annotations

import ast

FORMATTER_WORDS = frozenset({"Formatter", "_string", "string"})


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

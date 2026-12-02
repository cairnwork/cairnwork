"""The narrow pickle/marshal serialization statements allowed by the candidate word scan."""

from __future__ import annotations

import ast

_MODULES = frozenset({"pickle", "marshal"})
_SERIALIZERS = frozenset({"dump", "dumps"})
_MARK = "_serializer_file"


def mark_serializer_file(tree: ast.AST) -> bool:
    """Tag every node when the candidate holds a direct serializer call; a bare import of
    pickle/marshal is allowed only in such a file. Returns whether the file is marked."""
    if not has_serializer_call(tree):
        return False
    for part in ast.walk(tree):
        setattr(part, _MARK, True)
    return True


def allowed_serialization_statement(node: ast.AST) -> bool:
    """Allow plain module imports and direct module.dump(s) calls; from-imports stay refused."""
    if isinstance(node, ast.Import):
        return (
            getattr(node, _MARK, False)
            and bool(node.names)
            and all(alias.name in _MODULES and alias.asname is None for alias in node.names)
        )
    calls = [part for part in ast.walk(node) if isinstance(part, ast.Call)]
    serializers = [
        call
        for call in calls
        if isinstance(call.func, ast.Attribute)
        and isinstance(call.func.value, ast.Name)
        and call.func.value.id in _MODULES
        and call.func.attr in _SERIALIZERS
    ]
    if not serializers:
        return False
    if any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "dump"
        and not _safe_dump_target(call, node)
        for call in serializers
    ):
        return False
    serializer_calls = {id(call) for call in serializers}
    allowed_attrs = {id(call.func) for call in serializers}
    # Also permit pickle.HIGHEST_PROTOCOL as the protocol argument. Any other pickle/marshal
    # reference in the statement keeps the normal hot-word refusal.
    for part in ast.walk(node):
        if isinstance(part, ast.Attribute) and id(part.value) in serializer_calls:
            return False
        if isinstance(part, ast.Attribute) and isinstance(part.value, ast.Name):
            if part.value.id in _MODULES and id(part) not in allowed_attrs:
                if not (
                    part.value.id == "pickle"
                    and part.attr == "HIGHEST_PROTOCOL"
                    and isinstance(part.ctx, ast.Load)
                ):
                    return False
        elif isinstance(part, ast.Name) and part.id in _MODULES:
            if not any(
                isinstance(call.func, ast.Attribute) and part is call.func.value
                for call in serializers
            ):
                if not any(
                    isinstance(parent, ast.Attribute)
                    and parent.value is part
                    and parent.attr == "HIGHEST_PROTOCOL"
                    for parent in ast.walk(node)
                ):
                    return False
    return not _foreign_hot_text(node, serializers)


def _safe_dump_target(call: ast.Call, statement: ast.AST) -> bool:
    """A dump target must be an opaque handle, and the statement must name no code path."""
    target = (
        call.args[1]
        if len(call.args) > 1
        else next((kw.value for kw in call.keywords if kw.arg == "file"), None)
    )
    if target is None or isinstance(target, ast.Constant):
        return False
    if (
        isinstance(target, ast.Call)
        and isinstance(target.func, ast.Name)
        and target.func.id == "open"
    ):
        return False
    for part in ast.walk(statement):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            if part.value.lower().endswith((".py", ".pyc", ".pth", ".so", ".pyd")):
                return False
    return True


def _names(part: ast.AST) -> list[str]:
    """Every identifier or string/bytes constant carried directly by one node."""
    out: list[str] = []
    for field in ("id", "attr", "arg", "name", "asname"):
        value = getattr(part, field, None)
        if isinstance(value, str):
            out.append(value)
    if isinstance(part, ast.keyword) and part.arg:
        out.append(part.arg)
    if isinstance(part, ast.Constant) and isinstance(part.value, (str, bytes)):
        out.append(part.value if isinstance(part.value, str) else part.value.decode("latin-1"))
    return out


def _foreign_hot_text(node: ast.AST, serializers: list[ast.Call]) -> bool:
    """A pickle/marshal word outside the exact serializer module names (piggyback guard)."""
    exempt = {id(call.func.value) for call in serializers if isinstance(call.func, ast.Attribute)}
    exempt |= {
        id(part.value)
        for part in ast.walk(node)
        if isinstance(part, ast.Attribute) and part.attr == "HIGHEST_PROTOCOL"
    }
    for part in ast.walk(node):
        if id(part) in exempt:
            continue
        for text in _names(part):
            if any(module in text.lower() for module in _MODULES):
                return True
    return False


def has_serializer_call(tree: ast.AST) -> bool:
    return any(
        isinstance(part, ast.Call)
        and isinstance(part.func, ast.Attribute)
        and isinstance(part.func.value, ast.Name)
        and part.func.value.id in _MODULES
        and part.func.attr in _SERIALIZERS
        for part in ast.walk(tree)
    )

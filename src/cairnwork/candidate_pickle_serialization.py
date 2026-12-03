"""The narrow pickle/marshal serialization statements allowed by the candidate word scan."""

from __future__ import annotations

import ast
import re

from cairnwork.candidate_import_version import os_references_allowed

_MODULES = frozenset({"pickle", "marshal"})
_SERIALIZERS = frozenset({"dump", "dumps"})
_MARK = "_serializer_file"
_SAFE_SEGMENT = re.compile(r"[A-Za-z0-9_.-]+\Z")


def mark_serializer_file(tree: ast.AST) -> bool:
    """Tag every node when the candidate holds a direct serializer call; a bare import of
    pickle/marshal is allowed only in such a file. Returns whether the file is marked."""
    if not has_serializer_call(tree) or not os_references_allowed(tree):
        return False
    for part in ast.walk(tree):
        setattr(part, _MARK, True)
    return True


def allowed_serialization_statement(node: ast.AST, module: ast.AST | None = None) -> bool:
    """Allow plain module imports and direct module.dump(s) calls; from-imports stay refused."""
    if isinstance(node, ast.Import):
        return (
            getattr(node, _MARK, False)
            and bool(node.names)
            and all(
                alias.name in _MODULES | {"io", "os"} and alias.asname is None
                for alias in node.names
            )
        )
    if isinstance(node, ast.ImportFrom):
        return (
            getattr(node, _MARK, False)
            and node.module == "io"
            and len(node.names) == 1
            and node.names[0].name == "BytesIO"
            and node.names[0].asname is None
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
        return _safe_binding_statement(node, module)
    if any(
        isinstance(call.func, ast.Attribute)
        and call.func.attr == "dump"
        and not _safe_dump_target(call, node, module)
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


def _safe_binding_statement(node: ast.AST, module: ast.AST | None) -> bool:
    if not isinstance(node, (ast.Assign, ast.With, ast.AsyncWith)):
        return False
    for part in ast.walk(node):
        if (
            isinstance(part, ast.Call)
            and isinstance(part.func, ast.Name)
            and part.func.id == "open"
        ):
            if _valid_open(part, module):
                return True
    return False


def _safe_dump_target(call: ast.Call, statement: ast.AST, module: ast.AST | None) -> bool:
    """Permit memory buffers or one whole-file handle opened in exact ``wb`` mode."""
    target = (
        call.args[1]
        if len(call.args) > 1
        else next((kw.value for kw in call.keywords if kw.arg == "file"), None)
    )
    if target is None:
        return False
    if _is_bytes_io(target):
        return True
    if not isinstance(target, ast.Name) or module is None:
        return False
    scope = _enclosing_scope(module, call)
    if isinstance(scope, ast.ClassDef):
        return False
    bindings = _handle_bindings(scope, target.id, module)
    if len(bindings) != 1 or bindings[0] is None:
        return False
    if _module_name_bound(module, "open"):
        return False
    return _handle_loads_are_safe(scope, target.id, call)


def _handle_loads_are_safe(scope: ast.AST, name: str, dump: ast.Call) -> bool:
    parents = {
        child: parent for parent in ast.walk(scope) for child in ast.iter_child_nodes(parent)
    }
    for part in ast.walk(scope):
        if not isinstance(part, ast.Name) or part.id != name or not isinstance(part.ctx, ast.Load):
            continue
        parent = parents.get(part)
        if parent is dump and _dump_file_argument(dump) is part:
            continue
        close = parents.get(parent) if parent is not None else None
        if (
            isinstance(parent, ast.Attribute)
            and parent.value is part
            and parent.attr == "close"
            and isinstance(close, ast.Call)
            and close.func is parent
            and not close.args
            and not close.keywords
            and isinstance(parents.get(close), ast.Expr)
        ):
            continue
        return False
    return True


def _dump_file_argument(call: ast.Call) -> ast.AST | None:
    return (
        call.args[1]
        if len(call.args) > 1
        else next((kw.value for kw in call.keywords if kw.arg == "file"), None)
    )


def _is_bytes_io(node: ast.AST) -> bool:
    if not isinstance(node, ast.Call) or node.args or node.keywords:
        return False
    if isinstance(node.func, ast.Name):
        return node.func.id == "BytesIO"
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == "BytesIO"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "io"
    )


def _enclosing_scope(module: ast.AST, child: ast.AST) -> ast.AST:
    scopes = [
        module,
        *(
            n
            for n in ast.walk(module)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
        ),
    ]
    containing = [scope for scope in scopes if child in ast.walk(scope)]
    return min(containing, key=lambda scope: sum(1 for _ in ast.walk(scope)))


def _handle_bindings(scope: ast.AST, name: str, module: ast.AST) -> list[ast.Call | None]:
    """Return every binding of the handle name across the complete candidate module."""
    bindings: list[ast.Call | None] = []
    parents = {
        child: parent for parent in ast.walk(module) for child in ast.iter_child_nodes(parent)
    }
    for part in ast.walk(module):
        if (
            isinstance(part, ast.Name)
            and part.id == name
            and isinstance(part.ctx, (ast.Store, ast.Del))
        ):
            parent = parents.get(part)
            grandparent = parents.get(parent) if parent is not None else None
            statement = parent if isinstance(parent, ast.stmt) else grandparent
            if isinstance(statement, ast.stmt) and _open_call(statement, name, module):
                bindings.append(_open_call(statement, name, module))
            else:
                bindings.append(None)
        elif isinstance(part, ast.arg) and part.arg == name:
            bindings.append(None)
        elif isinstance(part, ast.alias) and (part.asname or part.name.split(".")[0]) == name:
            bindings.append(None)
        elif isinstance(part, (ast.Global, ast.Nonlocal)) and name in part.names:
            bindings.append(None)
        elif isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and (
            part.name == name
        ):
            bindings.append(None)
        elif isinstance(part, ast.ExceptHandler) and part.name == name:
            bindings.append(None)
        elif isinstance(part, (ast.MatchAs, ast.MatchStar)) and part.name == name:
            bindings.append(None)
        elif isinstance(part, ast.MatchMapping) and part.rest == name:
            bindings.append(None)
    return bindings


def _open_call(statement: ast.AST, name: str, module: ast.AST) -> ast.Call | None:
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
        if isinstance(target, ast.Name) and target.id == name:
            value = statement.value
            if isinstance(value, ast.Call) and _valid_open(value, module):
                return value
    if isinstance(statement, (ast.With, ast.AsyncWith)):
        for item in statement.items:
            target, value = item.optional_vars, item.context_expr
            if (
                isinstance(target, ast.Name)
                and target.id == name
                and isinstance(value, ast.Call)
                and _valid_open(value, module)
            ):
                return value
    return None


def _valid_open(node: ast.AST, module: ast.AST | None = None) -> bool:
    """Accept only ``open(path, "wb")`` or ``open(path, mode="wb")`` at a safe path."""
    if (
        not isinstance(node, ast.Call)
        or not isinstance(node.func, ast.Name)
        or node.func.id != "open"
        or len(node.args) not in {1, 2}
        or len(node.args) > 2
        or any(keyword.arg != "mode" for keyword in node.keywords)
        or len(node.keywords) > 1
        or (len(node.args) == 2 and any(keyword.arg == "mode" for keyword in node.keywords))
    ):
        return False
    path = node.args[0]
    mode = (
        node.args[1]
        if len(node.args) == 2
        else next((keyword.value for keyword in node.keywords if keyword.arg == "mode"), None)
    )
    if module is not None and _module_name_bound(module, "open"):
        return False
    if not isinstance(mode, ast.Constant) or mode.value != "wb":
        return False
    leaf = _path_leaf(path)
    if leaf is None:
        return False
    if not _safe_path_constants(path):
        return False
    lowered = leaf.lower()
    suffixes = (".pkl", ".pickle", ".dat", ".bin", ".marshal")
    return lowered.endswith(suffixes) and not any(
        x in lowered[: -len(next(s for s in suffixes if lowered.endswith(s)))]
        for x in (".pth", ".py", ".so", ".pyd")
    )


def _module_name_bound(module: ast.AST, name: str) -> bool:
    for part in ast.walk(module):
        if (
            isinstance(part, ast.Name)
            and part.id == name
            and isinstance(part.ctx, (ast.Store, ast.Del))
        ):
            return True
        if isinstance(part, ast.arg) and part.arg == name:
            return True
        if isinstance(part, (ast.Global, ast.Nonlocal)) and name in part.names:
            return True
        if (
            isinstance(part, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
            and part.name == name
        ):
            return True
        if isinstance(part, ast.alias) and (
            part.asname == name or (part.asname is None and part.name == name)
        ):
            return True
        if isinstance(part, ast.ExceptHandler) and part.name == name:
            return True
        if isinstance(part, ast.MatchAs) and part.name == name:
            return True
        if isinstance(part, ast.MatchStar) and part.name == name:
            return True
        if isinstance(part, ast.MatchMapping) and part.rest == name:
            return True
    return False


def _safe_path_constants(node: ast.AST) -> bool:
    """Require relative forward-slash path pieces without traversal or home/absolute roots."""
    for part in ast.walk(node):
        if isinstance(part, ast.Constant) and isinstance(part.value, str):
            value = part.value
            if (
                not value
                or "\x00" in value
                or "\\" in value
                or value.startswith(("/", "~"))
                or any(segment == ".." for segment in value.split("/"))
                or not all(_SAFE_SEGMENT.fullmatch(segment) for segment in value.split("/"))
            ):
                return False
    return True


def _path_leaf(node: ast.AST | None) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value.rsplit("/", 1)[-1]
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
        right = _path_leaf(node.right)
        return right if right is not None else None
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "join"
    ):
        if (
            isinstance(node.func.value, ast.Attribute)
            and node.func.value.attr == "path"
            and isinstance(node.func.value.value, ast.Name)
            and node.func.value.value.id == "os"
            and node.args
        ):
            last = node.args[-1]
            return (
                last.value
                if isinstance(last, ast.Constant) and isinstance(last.value, str)
                else None
            )
    return None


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

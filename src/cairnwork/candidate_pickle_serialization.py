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


def allowed_serialization_statement(node: ast.AST, module: ast.AST | None = None) -> bool:
    """Allow plain module imports and direct module.dump(s) calls; from-imports stay refused."""
    if isinstance(node, ast.Import):
        return (
            getattr(node, _MARK, False)
            and bool(node.names)
            and all(
                alias.name in _MODULES | {"io"} and alias.asname is None for alias in node.names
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
        return _safe_binding_statement(node)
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


def _safe_binding_statement(node: ast.AST) -> bool:
    if not isinstance(node, (ast.Assign, ast.With, ast.AsyncWith)):
        return False
    for part in ast.walk(node):
        if (
            isinstance(part, ast.Call)
            and isinstance(part.func, ast.Name)
            and part.func.id == "open"
        ):
            if _valid_open(part):
                return True
    return False


def _safe_dump_target(call: ast.Call, statement: ast.AST, module: ast.AST | None) -> bool:
    """Permit memory buffers or a uniquely bound handle opened at a safe data path."""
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
    bindings = _handle_bindings(scope, target.id)
    return len(bindings) == 1 and bindings[0] is not None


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


def _handle_bindings(scope: ast.AST, name: str) -> list[ast.Call | None]:
    bindings: list[ast.Call | None] = []
    args = getattr(getattr(scope, "args", None), "args", [])
    if any(arg.arg == name for arg in args):
        return [None]
    for statement in getattr(scope, "body", []):
        if isinstance(statement, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            if any(isinstance(target, ast.Name) and target.id == name for target in targets):
                bindings.append(_open_call(statement, name))
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            for item in statement.items:
                if isinstance(item.optional_vars, ast.Name) and item.optional_vars.id == name:
                    bindings.append(_open_call(statement, name))
        elif isinstance(statement, ast.Delete) and any(
            isinstance(target, ast.Name) and target.id == name for target in statement.targets
        ):
            bindings.append(None)
    return bindings


def _open_call(statement: ast.AST, name: str) -> ast.Call | None:
    if isinstance(statement, ast.Assign) and len(statement.targets) == 1:
        target = statement.targets[0]
        if isinstance(target, ast.Name) and target.id == name:
            value = statement.value
            if isinstance(value, ast.Call) and _valid_open(value):
                return value
    if isinstance(statement, (ast.With, ast.AsyncWith)):
        for item in statement.items:
            target, value = item.optional_vars, item.context_expr
            if (
                isinstance(target, ast.Name)
                and target.id == name
                and isinstance(value, ast.Call)
                and _valid_open(value)
            ):
                return value
    return None


def _valid_open(node: ast.AST) -> bool:
    if (
        not isinstance(node, ast.Call)
        or not isinstance(node.func, ast.Name)
        or node.func.id != "open"
        or len(node.args) != 2
        or node.keywords
    ):
        return False
    path, mode = node.args
    if not isinstance(mode, ast.Constant) or not isinstance(mode.value, str):
        return False
    leaf = _path_leaf(path)
    if leaf is None:
        return False
    lowered = leaf.lower()
    suffixes = (".pkl", ".pickle", ".dat", ".bin", ".marshal")
    return lowered.endswith(suffixes) and not any(
        x in lowered[: -len(next(s for s in suffixes if lowered.endswith(s)))]
        for x in (".pth", ".py", ".so", ".pyd")
    )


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

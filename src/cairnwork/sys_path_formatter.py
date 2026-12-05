"""Same-file signals for string.Formatter and logging's private formatter machinery (#2033).

Both checks are plain signals: they refuse only when a shadow file also exists. Nothing here
follows imports across files (that is #2099).
"""

from __future__ import annotations

import ast

FORMATTER_WORDS = frozenset({"Formatter", "_string", "string"})
_HOOK_NAMES = frozenset({"format_field", "convert_field"})


def uses_string_formatter(nodes: list[ast.AST]) -> bool:
    """Whether nodes import the stdlib formatter by source, not by a coincidental name."""
    string_names: set[str] = set()
    formatter_imported = False
    logging_names: set[str] = set()
    logging_star = False
    for node in nodes:
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "_string":
                    return True
                if alias.name == "string":
                    string_names.add(alias.asname or "string")
                if alias.name == "logging":
                    logging_names.add(alias.asname or "logging")
        elif isinstance(node, ast.ImportFrom) and node.level == 0:
            if node.module == "_string":
                return True
            if node.module == "logging" and any(
                alias.name == "_str_formatter" for alias in node.names
            ):
                return True
            if node.module == "logging" and any(alias.name == "*" for alias in node.names):
                logging_star = True
            if node.module == "string" and any(
                alias.name in {"Formatter", "*"} for alias in node.names
            ):
                formatter_imported = True
    if formatter_imported:
        return True
    return _reaches_formatter_object(nodes, string_names, logging_names, logging_star)


_FORMATTER_METHODS = frozenset(
    {"get_field", "get_value", "vformat", "format_field", "convert_field"}
)


def _operator_reach(node: ast.AST) -> bool:
    """operator.attrgetter('Formatter') or methodcaller('get_field', ...) in a file using string."""
    if not (isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant)):
        return False
    func = node.func
    name = func.id if isinstance(func, ast.Name) else getattr(func, "attr", "")
    value = node.args[0].value
    if name == "attrgetter":
        return value == "Formatter"
    return name == "methodcaller" and value in _FORMATTER_METHODS


def _reaches_formatter_object(
    nodes: list[ast.AST], string_names: set[str], logging_names: set[str], logging_star: bool
) -> bool:
    """Whether nodes reach the formatter by getattr, a dynamic import or an attribute."""
    dynamic_string = False
    dynamic_logging = False
    for node in nodes:
        if string_names and _operator_reach(node):
            return True
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
        ):
            if len(node.args) >= 2 and isinstance(node.args[0], ast.Name):
                attr = node.args[1]
                if (
                    node.args[0].id in string_names
                    and isinstance(attr, ast.Constant)
                    and attr.value == "Formatter"
                ):
                    return True
                if (
                    node.args[0].id in logging_names
                    and isinstance(attr, ast.Constant)
                    and attr.value == "_str_formatter"
                ):
                    return True
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if (
                node.func.attr == "import_module"
                and node.args
                and isinstance(node.args[0], ast.Constant)
            ):
                dynamic_string |= node.args[0].value == "string"
                dynamic_logging |= node.args[0].value == "logging"
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "__import__"
        ):
            dynamic_string |= bool(
                node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "string"
            )
            dynamic_logging |= bool(
                node.args
                and isinstance(node.args[0], ast.Constant)
                and node.args[0].value == "logging"
            )
    if dynamic_string and any(
        isinstance(n, ast.Constant) and n.value == "Formatter" for n in nodes
    ):
        return True
    if (dynamic_logging or logging_star) and any(
        isinstance(n, ast.Constant) and n.value == "_str_formatter" for n in nodes
    ):
        return True
    if logging_star and any(isinstance(n, ast.Name) and n.id == "_str_formatter" for n in nodes):
        return True
    return any(
        isinstance(node, ast.Attribute)
        and node.attr == "Formatter"
        and isinstance(node.value, ast.Name)
        and node.value.id in string_names
        for node in nodes
    ) or any(
        isinstance(node, ast.Attribute)
        and node.attr == "_str_formatter"
        and isinstance(node.value, ast.Name)
        and node.value.id in logging_names
        for node in nodes
    )


def has_formatter_receiver_signal(data: bytes, old: bytes | None = None) -> bool:
    """Match hook binding or ``vformat`` use without needing to identify the receiver."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    prior: set[str] = set()
    if old is not None:
        try:
            prior = _hook_statements(ast.parse(old))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            prior = set()
    return bool(_hook_statements(tree) - prior)


def _hook_statements(tree: ast.AST) -> set[str]:
    """Dumps of the whole statements holding a hook node (not only the left-hand side)."""
    found: set[str] = set()

    def visit(node: ast.AST, stmt: ast.AST | None) -> None:
        if isinstance(node, ast.stmt):
            stmt = node
        if _hook_node(node):
            found.add(ast.dump(stmt if stmt is not None else node, include_attributes=False))
        for child in ast.iter_child_nodes(node):
            visit(child, stmt)

    visit(tree, None)
    return found


def _hook_node(node: ast.AST) -> bool:
    # Any binding shape without a def: class-body or plain name store, keyword, dict key or
    # string constant naming a hook (also catches aliased partial, dict(...), computed type()).
    if isinstance(node, ast.Name) and node.id in _HOOK_NAMES:
        return isinstance(node.ctx, ast.Store)
    if isinstance(node, ast.keyword) and node.arg in _HOOK_NAMES:
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        if node.value in _HOOK_NAMES:
            return True
    if (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "type"
        and len(node.args) == 3
        and not isinstance(node.args[2], ast.Dict)
    ):
        return True
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in _HOOK_NAMES:
        return True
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
            isinstance(key, ast.Constant) and key.value in _HOOK_NAMES for key in node.args[2].keys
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
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "setattr":
        if len(node.args) > 1 and isinstance(node.args[1], ast.Constant):
            if node.args[1].value in _HOOK_NAMES:
                return True
    if (
        isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and node.attr in _HOOK_NAMES
    ):
        return True
    return False

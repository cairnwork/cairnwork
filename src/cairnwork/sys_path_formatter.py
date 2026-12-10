"""Same-file signals for string.Formatter and logging's private formatter machinery (#2033).

Both checks are plain signals: they refuse only when a shadow file also exists. Nothing here
follows imports across files (that is #2099).
"""

from __future__ import annotations

import ast
from collections import Counter

FORMATTER_WORDS = frozenset({"Formatter", "_string", "string", "logging", "_str_formatter"})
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
    """Whether a changed statement can bind a formatter hook (#2033, design A).

    The signal is keyed on *where* a name gets bound, not on how: any added statement inside a
    class with a base (A1), or any added statement that can build a class at run time (A2), plus
    the older hook-name and ``vformat`` shapes. Statements are compared to base as a counted
    multiset keyed on the enclosing class headers too. Failing to read the candidate fails
    closed (True); failing to read base only drops the prior set, which is also tighter.
    """
    try:
        new = _signal_statements(ast.parse(data))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return True
    prior: Counter[str] = Counter()
    if old is not None:
        try:
            prior = _signal_statements(ast.parse(old))
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            prior = Counter()
    return bool(new - prior)


_CLASS_MAKERS = frozenset(
    {"type", "new_class", "prepare_class", "__class__", "__build_class__", "partial",
     "partialmethod"}
)  # fmt: skip


def _signal_statements(tree: ast.AST) -> Counter[str]:
    """Multiset of signalling statements, each keyed on its enclosing class headers."""
    found: Counter[str] = Counter()
    bound = _bound_names(tree)

    def visit(node: ast.AST, headers: str, based: bool) -> None:
        if isinstance(node, ast.stmt):
            key = headers + ast.dump(node, include_attributes=False)
            if based or _own_parts_signal(node, bound):
                found[key] += 1
            if isinstance(node, ast.ClassDef):
                headers += _header(node) + "/"
                based = based or _based(node, bound)
        for child in ast.iter_child_nodes(node):
            visit(child, headers, based)

    visit(tree, "", False)
    return found


def _bound_names(tree: ast.AST) -> frozenset[str]:
    """Every name the file binds anywhere (S1): a builtin it rebinds is not trusted as one."""
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            names.add(node.id)
        elif isinstance(node, ast.alias):
            names.add(node.asname or node.name.split(".", 1)[0])
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)) and node.name:
            names.add(node.name)
        elif isinstance(node, ast.MatchMapping) and node.rest:
            names.add(node.rest)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            names.update(node.names)
    return frozenset(names)


def _header(node: ast.ClassDef) -> str:
    parts = [node.name, *node.bases, *node.keywords, *node.decorator_list]
    return "|".join(
        p if isinstance(p, str) else ast.dump(p, include_attributes=False) for p in parts
    )


def _based(node: ast.ClassDef, bound: frozenset[str]) -> bool:
    """A1: a class whose body can reach another class's machinery (any base but the builtin
    ``object``, any keyword such as ``metaclass=``, or any decorator, which may return a new
    class). ``object`` is the builtin only when the file never binds that name."""
    if node.keywords or node.decorator_list:
        return True
    plain = "object" not in bound
    return not all(plain and isinstance(b, ast.Name) and b.id == "object" for b in node.bases)


def _own_parts(stmt: ast.stmt) -> list[ast.AST]:
    """stmt and every node under it that is not inside a nested statement."""
    out: list[ast.AST] = [stmt]
    todo = [c for c in ast.iter_child_nodes(stmt) if not isinstance(c, ast.stmt)]
    while todo:
        node = todo.pop()
        out.append(node)
        todo.extend(c for c in ast.iter_child_nodes(node) if not isinstance(c, ast.stmt))
    return out


def _own_parts_signal(stmt: ast.stmt, bound: frozenset[str]) -> bool:
    parts = _own_parts(stmt)
    plain = "type" not in bound  # ``type(x)`` is the builtin only when the file never binds it
    exempt = {id(p.func) for p in parts if plain and isinstance(p, ast.Call) and _plain_type_of(p)}
    return any(_hook_node(p) or (id(p) not in exempt and _makes_class(p)) for p in parts)


def _plain_type_of(node: ast.AST) -> bool:
    """``type(x)``: one plain positional argument, which only reads a type."""
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "type"
        and len(node.args) == 1
        and not isinstance(node.args[0], ast.Starred)
        and not node.keywords
    )


def _makes_class(node: ast.AST) -> bool:
    """A2: a node that can build a class at run time without a ``class`` statement."""
    if isinstance(node, ast.Call):
        if any(isinstance(a, ast.Starred) for a in node.args):
            return True
        if any(k.arg is None for k in node.keywords):
            return True
        if not isinstance(node.func, (ast.Name, ast.Attribute)):
            return True  # call of a call or subscript: partial(type, ...)(ns), type(B)(...)
        # a metaclass called by any name needs (name, bases, namespace) positionally
        return len(node.args) >= 3
    if isinstance(node, ast.Name):
        return node.id in _CLASS_MAKERS
    if isinstance(node, ast.Attribute):
        return node.attr in _CLASS_MAKERS
    if isinstance(node, ast.alias):
        return node.name.rsplit(".", 1)[-1] in _CLASS_MAKERS or node.name == "*"
    if isinstance(node, ast.keyword):
        return node.arg == "metaclass"
    return False


def _hook_node(node: ast.AST) -> bool:
    """Older hook-name shapes, kept as they only tighten."""
    if isinstance(node, ast.Name) and node.id in _HOOK_NAMES:
        return isinstance(node.ctx, ast.Store)
    if isinstance(node, ast.keyword) and node.arg in _HOOK_NAMES:
        return True
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value in _HOOK_NAMES
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        return node.name in _HOOK_NAMES
    if isinstance(node, ast.alias):
        return (node.asname or node.name) in _HOOK_NAMES
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        return node.func.attr == "vformat"
    return (
        isinstance(node, ast.Attribute)
        and isinstance(node.ctx, ast.Store)
        and node.attr in _HOOK_NAMES
    )

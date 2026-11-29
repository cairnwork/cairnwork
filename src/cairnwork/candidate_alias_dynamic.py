"""Ways a module can reach a bound name by a string, so that no ``Name`` load shows the use (#1924).

``orig = Path.write_text`` is only harmless while nothing can look ``orig`` up by name. A module
with any entry below, or a name that appears as a string, attribute or keyword, gets no exemption
at all. Pure ``ast`` checks; imports nothing from the other alias modules.
"""

from __future__ import annotations

import ast

DYNAMIC_NAMES = frozenset(
    {"globals", "vars", "locals", "dir", "eval", "exec", "compile", "__import__", "importlib"}
    | {"import_module", "__builtins__", "__dict__", "__getattribute__", "f_globals", "f_locals"}
    | {"_getframe", "currentframe", "getmembers", "attrgetter", "__main__", "inspect", "gc"}
)
_DYNAMIC_MODULES = frozenset({"importlib", "inspect", "gc", "__main__"})
_REFLECTORS = frozenset({"getattr", "setattr", "delattr", "hasattr"})
_REGEX_MODULES = frozenset({"re", "regex"})


def _is_str(node: ast.AST) -> bool:
    return isinstance(node, ast.Constant) and isinstance(node.value, str)


def _built_string(node: ast.AST) -> bool:
    """A string assembled by an operation: ``'a' + b``, ``f'..'``, ``', '.join(x)``, ``.format``."""
    if isinstance(node, ast.JoinedStr):
        return True
    if isinstance(node, ast.BinOp):
        return _is_str(node.left) or _is_str(node.right)
    return isinstance(node, ast.Call) and (
        isinstance(node.func, ast.Attribute) and node.func.attr in {"join", "format"}
    )


def _imports_dynamic(node: ast.AST) -> bool:
    if isinstance(node, ast.Import):
        return any(a.name.split(".")[0] in _DYNAMIC_MODULES for a in node.names)
    if isinstance(node, ast.ImportFrom):
        root = (node.module or "").split(".")[0]
        return root in _DYNAMIC_MODULES or any(a.name in DYNAMIC_NAMES for a in node.names)
    return False


def _dynamic_name(node: ast.AST) -> bool:
    if isinstance(node, ast.Name):
        return node.id in DYNAMIC_NAMES
    if not isinstance(node, ast.Attribute):
        return False
    if node.attr == "compile" and isinstance(node.value, ast.Name):
        if node.value.id in _REGEX_MODULES:
            return False
    if node.attr == "modules" and isinstance(node.value, ast.Name) and node.value.id == "sys":
        return True
    return node.attr in DYNAMIC_NAMES


def _reflects_by_variable(node: ast.Call) -> bool:
    """``getattr(x, n)``: a name that is not a literal string."""
    if not (isinstance(node.func, ast.Name) and node.func.id in _REFLECTORS):
        return False
    starred = any(isinstance(a, ast.Starred) for a in node.args)
    return starred or len(node.args) < 2 or not _is_str(node.args[1])


def _uses_built_string(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        return _built_string(node.slice)
    if isinstance(node, ast.Call):
        return any(_built_string(a) for a in [*node.args, *(k.value for k in node.keywords)])
    return False


def has_dynamic_entry(tree: ast.AST) -> bool:
    """Whether the module can look a name up by string at all."""
    for node in ast.walk(tree):
        if _dynamic_name(node) or _imports_dynamic(node) or _uses_built_string(node):
            return True
        if isinstance(node, ast.Call) and _reflects_by_variable(node):
            return True
    return False


def name_in_text_position(tree: ast.AST, name: str, skip: frozenset[int] = frozenset()) -> bool:
    """The name as a string constant, an attribute or a keyword: reachable without a ``Name``.
    ``skip`` holds ids of constants that are known read-mode literals, not lookups."""
    for node in ast.walk(tree):
        if _is_str(node) and id(node) not in skip and node.value == name:  # type: ignore[attr-defined]
            return True
        if isinstance(node, ast.Attribute) and node.attr == name:
            return True
        if isinstance(node, ast.keyword) and node.arg == name:
            return True
    return False

"""Detect edits that reach string.Formatter or logging's private formatter machinery (#2033).

Repository imports and re-exports are followed. A narrow legacy hook check is retained for the
existing direct format_field/convert_field signals when formatter provenance is not visible.
"""

from __future__ import annotations

import ast
import sys

from cairnwork.candidate_shadow import _module_name
from cairnwork.git_read_cap import read_git_bytes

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


def _reaches_formatter_object(
    nodes: list[ast.AST], string_names: set[str], logging_names: set[str], logging_star: bool
) -> bool:
    """Whether nodes reach the formatter by getattr, a dynamic import or an attribute."""
    dynamic_string = False
    dynamic_logging = False
    for node in nodes:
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


def repo_formatter_reference(repo, commit: str, path: str, data: bytes) -> bool:
    """Follow imported repository modules and re-exports to protected formatter machinery."""
    try:
        tree = ast.parse(data)
        raw_tree = read_git_bytes(repo, "ls-tree", "-r", "--name-only", commit)
        entries = [p.decode() for p in raw_tree.splitlines()]
        modules = {_module_name(p): p for p in entries if p.endswith(".py") and _module_name(p)}
        pending = [(path, tree)]
        seen: set[str] = set()
        while pending:
            current, parsed = pending.pop()
            if current in seen:
                continue
            seen.add(current)
            if uses_string_formatter(list(ast.walk(parsed))):
                return True
            for node in ast.walk(parsed):
                names = []
                if isinstance(node, ast.Import):
                    names.extend(a.name for a in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    module = node.module
                    if node.level:
                        package = current.rpartition("/")[0].replace("/", ".")
                        if current.endswith("/__init__.py"):
                            package = current[: -len("/__init__.py")].replace("/", ".")
                        prefix = package.split(".")[
                            : max(0, len(package.split(".")) - node.level + 1)
                        ]
                        module = ".".join([*prefix, module] if module else prefix)
                    if module:
                        names.append(module)
                for name in names:
                    parts = name.split(".")
                    for end in range(len(parts), 0, -1):
                        mod = ".".join(parts[:end])
                        target = modules.get(mod)
                        if target:
                            raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{target}")
                            pending.append((target, ast.parse(raw)))
                            break
        return False
    except (SyntaxError, ValueError, OSError, RecursionError, MemoryError):
        return False


def has_formatter_receiver_signal(data: bytes, old: bytes | None = None) -> bool:
    """Match hook binding or ``vformat`` use without needing to identify the receiver."""
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False
    prior: set[str] = set()
    if old is not None:
        try:
            old_tree = ast.parse(old)
            prior = {
                ast.dump(node, include_attributes=False)
                for node in ast.walk(old_tree)
                if _hook_node(node)
            }
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            prior = set()
    for node in ast.walk(tree):
        if _hook_node(node) and ast.dump(node, include_attributes=False) not in prior:
            return True
    return False


def _hook_node(node: ast.AST) -> bool:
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


_CLASS_HOOKS = frozenset(
    {
        "parse", "get_value", "get_field", "format_field", "convert_field",
        "check_unused_args", "format", "vformat",
    }
)  # fmt: skip
_UNSAFE_STDLIB = frozenset({"string", "_string"})


def untraceable_hook_class(repo, commit: str, path: str, data: bytes, old: bytes | None) -> bool:
    """Whether an added or changed class defines a formatter hook over an untraceable base."""
    try:
        tree = ast.parse(data)
        prior: set[str] = set()
        if old is not None:
            prior = {ast.dump(n) for n in ast.walk(ast.parse(old)) if _is_func(n)}
        classes = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
        suspects = [
            c for c in ast.walk(tree) if isinstance(c, ast.ClassDef) and _new_hook(c, prior)
        ]
        if not suspects:
            return False
        imports = _import_map(tree, path)
        raw = read_git_bytes(repo, "ls-tree", "-r", "--name-only", commit)
        entries = [p.decode() for p in raw.splitlines()]
        modules = {_module_name(p): p for p in entries if p.endswith(".py") and _module_name(p)}
        return any(
            not _bases_safe(c, classes, imports, modules, repo, commit, set()) for c in suspects
        )
    except (SyntaxError, ValueError, OSError, RecursionError, MemoryError):
        return False


def _is_func(node: ast.AST) -> bool:
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def _new_hook(cls: ast.ClassDef, prior: set[str]) -> bool:
    return any(
        isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
        and n.name in _CLASS_HOOKS
        and ast.dump(n) not in prior
        for n in cls.body
    )


def _import_map(tree: ast.Module, path: str) -> dict[str, tuple[str, int]]:
    """Local name -> (dotted module or module.name, relative level) for every import."""
    package = path.rpartition("/")[0].replace("/", ".")
    out: dict[str, tuple[str, int]] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = a.name.split(".")[0]
                out[a.asname or root] = (a.name if a.asname else root, 0)
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                base = node.module or ""
                out[a.asname or a.name] = (f"{base}.{a.name}" if base else a.name, node.level)
    out["__package__"] = (package, 0)
    return out


def _dotted(expr: ast.expr) -> list[str] | None:
    parts: list[str] = []
    while isinstance(expr, ast.Attribute):
        parts.append(expr.attr)
        expr = expr.value
    if not isinstance(expr, ast.Name):
        return None
    return [expr.id, *reversed(parts)]


def _bases_safe(cls, classes, imports, modules, repo, commit, seen) -> bool:
    if cls.name in seen:
        return False
    seen = seen | {cls.name}
    if cls.keywords and any(k.arg is None for k in cls.keywords):
        return False
    for base in cls.bases:
        parts = _dotted(base)
        if parts is None:
            return False
        if parts == ["object"]:
            continue
        if len(parts) == 1 and parts[0] in classes:
            if not _bases_safe(classes[parts[0]], classes, imports, modules, repo, commit, seen):
                return False
            continue
        if not _import_safe(parts, imports, modules, repo, commit):
            return False
    return True


def _import_safe(parts, imports, modules, repo, commit) -> bool:
    entry = imports.get(parts[0])
    if entry is None:
        return False
    target, level = entry
    dotted = ".".join([target, *parts[1:]])
    if level:
        pkg = imports["__package__"][0].split(".")
        pkg = pkg[: max(0, len(pkg) - level + 1)]
        dotted = ".".join([*pkg, dotted])
    names = dotted.split(".")
    for end in range(len(names) - 1, 0, -1):
        target_path = modules.get(".".join(names[:end]))
        if target_path:
            blob = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{target_path}")
            return not repo_formatter_reference(repo, commit, target_path, blob)
    if level:
        return False
    return names[0] in sys.stdlib_module_names and names[0] not in _UNSAFE_STDLIB

"""Detect aliased import machinery mutations and run-time written shadows (#1115)."""

from __future__ import annotations

import ast
import copy
from collections import Counter
from collections.abc import Sequence

from cairnwork.candidate_alias_paths import _is_path_edit_statement
from cairnwork.candidate_alias_trust import trusted_receivers
from cairnwork.candidate_alias_writes import (
    _exclusive_imported_names,
    _imported_names,
    _imported_openers,
    _is_write_statement,
    _module_aliases,
)
from cairnwork.candidate_reach import binds_search_path, is_docstring, references_doc

_BLOCK_FIELDS = ("body", "orelse", "finalbody", "handlers", "cases")
_DEF_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
_PARSE_ERRORS = (SyntaxError, ValueError, UnicodeError, RecursionError, MemoryError)

TABLES = frozenset({"modules", "meta_path", "path_hooks", "path_importer_cache"})

Key = tuple[str, str]


def _parse_source(data: bytes | None) -> ast.Module | None:
    if data is None:
        return None
    try:
        return ast.parse(data)
    except _PARSE_ERRORS:
        return None


def _collect_statements(
    nodes: Sequence[ast.AST],
    scope: str,
    items: list[tuple[Key, ast.AST]],
) -> None:
    for node in nodes:
        own = copy.copy(node)
        blocks: list[tuple[str, list[ast.AST]]] = []
        for field in _BLOCK_FIELDS:
            val = getattr(node, field, None)
            if isinstance(val, list):
                blocks.append((field, val))
                setattr(own, field, [])
        text = ast.unparse(own)
        items.append(((scope, text), own))
        name_or_text = node.name if isinstance(node, _DEF_NODES) else text
        inner = f"{scope}/{name_or_text}"
        for field, block in blocks:
            _collect_statements(block, f"{inner}:{field}", items)


def _collect_sys_names(tree: ast.Module) -> set[str]:
    sys_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "sys":
                    sys_names.add(alias.asname or "sys")
        elif isinstance(node, ast.ImportFrom):
            if node.module == "os" and node.level == 0:
                for alias in node.names:
                    if alias.name == "sys":
                        sys_names.add(alias.asname or "sys")

    changed = True
    while changed:
        before = len(sys_names)
        for node in ast.walk(tree):
            if isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)):
                value = node.value
                if value is None:
                    continue
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for target in targets:
                    sys_names.update(_sys_bound_names(target, value, sys_names))
            elif isinstance(node, (ast.For, ast.AsyncFor)):
                sys_names.update(_sys_bound_names(node.target, node.iter, sys_names))
            elif isinstance(node, (ast.With, ast.AsyncWith)):
                for item in node.items:
                    if item.optional_vars is not None:
                        sys_names.update(
                            _sys_bound_names(item.optional_vars, item.context_expr, sys_names)
                        )
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                positional = [*node.args.posonlyargs, *node.args.args]
                defaults = [None] * (len(positional) - len(node.args.defaults)) + list(
                    node.args.defaults
                )
                for arg, default in zip(positional, defaults, strict=False):
                    if isinstance(default, ast.Name) and default.id in sys_names:
                        sys_names.add(arg.arg)
                for arg, default in zip(node.args.kwonlyargs, node.args.kw_defaults, strict=False):
                    if isinstance(default, ast.Name) and default.id in sys_names:
                        sys_names.add(arg.arg)
        changed = len(sys_names) > before
    return sys_names


def _sys_bound_names(target: ast.AST, value: ast.AST, sys_names: set[str]) -> set[str]:
    if isinstance(target, ast.Name):
        if isinstance(value, ast.Name) and value.id in sys_names:
            return {target.id}
        if isinstance(value, (ast.Tuple, ast.List)) and any(
            isinstance(item, ast.Name) and item.id in sys_names for item in value.elts
        ):
            return {target.id}
        return set()
    if isinstance(target, (ast.Tuple, ast.List)) and isinstance(value, (ast.Tuple, ast.List)):
        return set().union(
            *(
                _sys_bound_names(t, v, sys_names)
                for t, v in zip(target.elts, value.elts, strict=False)
            )
        )
    return set()


def _has_table_attr(expr: ast.AST, sys_names: set[str]) -> bool:
    return any(
        isinstance(node, ast.Attribute)
        and node.attr in TABLES
        and (
            node.attr != "modules"
            or isinstance(node.value, ast.Name)
            and node.value.id in sys_names
        )
        for node in ast.walk(expr)
    )


def _collect_table_names(tree: ast.Module, sys_names: set[str]) -> set[str]:
    table_names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            if node.module == "sys" and node.level == 0:
                for alias in node.names:
                    if alias.name == "*":
                        table_names.update(TABLES)
                    elif alias.name in TABLES:
                        table_names.add(alias.asname or alias.name)

    changed = True
    while changed:
        before = len(table_names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Assign):
                matches = _has_table_attr(node.value, sys_names) or (
                    isinstance(node.value, ast.Name) and node.value.id in table_names
                )
                if matches:
                    for target in node.targets:
                        if isinstance(target, ast.Name):
                            table_names.add(target.id)
            elif isinstance(node, ast.NamedExpr):
                matches = _has_table_attr(node.value, sys_names) or (
                    isinstance(node.value, ast.Name) and node.value.id in table_names
                )
                if matches and isinstance(node.target, ast.Name):
                    table_names.add(node.target.id)
        changed = len(table_names) > before
    return table_names


def _is_alias_hot(node: ast.AST, sys_names: set[str], table_names: set[str]) -> bool:
    called = {id(p.func) for p in ast.walk(node) if isinstance(p, ast.Call)}
    for part in ast.walk(node):
        if isinstance(part, ast.Attribute) and part.attr == "modules" and id(part) not in called:
            return True  # any receiver: ``[sys][0].modules``, a parameter, a class attribute
        if (
            isinstance(part, ast.Attribute)
            and part.attr in TABLES
            and isinstance(part.value, ast.Name)
            and part.value.id in sys_names
        ):
            return True
        if isinstance(part, ast.Attribute) and part.attr in TABLES - {"modules"}:
            return True
        if (
            isinstance(part, ast.ImportFrom)
            and part.module == "sys"
            and part.level == 0
            and any(alias.name == "*" or alias.name in TABLES for alias in part.names)
        ):
            return True
        if isinstance(part, ast.Name) and part.id in table_names:
            return True
    return False


def _scan_alias_side(
    tree: ast.Module | None,
) -> tuple[Counter[Key], set[Key]]:
    if tree is None:
        return Counter(), set()
    sys_names = _collect_sys_names(tree)
    table_names = _collect_table_names(tree, sys_names)
    items: list[tuple[Key, ast.AST]] = []
    _collect_statements(tree.body, "", items)
    counts = Counter(key for key, _ in items)
    hot = {key for key, own in items if _is_alias_hot(own, sys_names, table_names)}
    return counts, hot


def alias_machinery_changed(old: bytes | None, new: bytes) -> bool:
    new_tree = _parse_source(new)
    if new_tree is None:
        raise ValueError("candidate source could not be parsed")
    old_tree = _parse_source(old)
    new_counts, new_hot = _scan_alias_side(new_tree)
    old_counts, old_hot = _scan_alias_side(old_tree)
    added = new_counts - old_counts
    removed = old_counts - new_counts
    return any(k in new_hot for k in added) or any(k in old_hot for k in removed)


def _has_write(tree: ast.Module) -> bool:
    items: list[tuple[Key, ast.AST]] = []
    _collect_statements(tree.body, "", items)
    openers = _imported_openers(tree)
    writers = _imported_names(
        tree,
        frozenset({"NamedTemporaryFile", "copyfileobj"}),
        frozenset({"tempfile", "shutil"}),
    )
    fileios = _exclusive_imported_names(tree, frozenset({"FileIO"}), frozenset({"io"}))
    flag_openers = _imported_names(tree, frozenset({"open"}), frozenset({"shelve", "dbm"}))
    modules = _module_aliases(tree)
    return any(
        _is_write_statement(own, openers, writers, modules, fileios, flag_openers)
        for _, own in items
    )


def _frozen_search_path_file(new_tree: ast.Module, old_tree: ast.Module | None) -> bool:
    """Frozen when one single version both binds the search path and writes a file."""
    if binds_search_path(new_tree) and _has_write(new_tree):
        return True
    return old_tree is not None and binds_search_path(old_tree) and _has_write(old_tree)


def frozen_search_path_change(old: bytes | None, new: bytes) -> bool:
    """Whether a change to a frozen file (old or new binds the search path and writes a file)."""
    new_tree = _parse_source(new)
    if new_tree is None or old is None or old == new:
        return False
    return _frozen_search_path_file(new_tree, _parse_source(old))


def runtime_shadow_added(old: bytes | None, new: bytes) -> bool:
    new_tree = _parse_source(new)
    if new_tree is None:
        raise ValueError("candidate source could not be parsed")
    old_tree = _parse_source(old)
    if frozen_search_path_change(old, new):
        return True

    new_items: list[tuple[Key, ast.AST]] = []
    _collect_statements(new_tree.body, "", new_items)
    new_counts = Counter(key for key, _ in new_items)

    old_counts: Counter[Key] = Counter()
    if old_tree is not None:
        old_items: list[tuple[Key, ast.AST]] = []
        _collect_statements(old_tree.body, "", old_items)
        old_counts = Counter(key for key, _ in old_items)

    added_counts = new_counts - old_counts
    if not added_counts:
        return False

    doc_reference = references_doc(new_tree) or (old_tree is not None and references_doc(old_tree))

    new_sys = _collect_sys_names(new_tree)
    trusted = trusted_receivers(new_tree, new_sys)
    added_items = [own for key, own in new_items if key in added_counts]
    openers = _imported_openers(new_tree)
    writers = _imported_names(
        new_tree,
        frozenset({"NamedTemporaryFile", "copyfileobj"}),
        frozenset({"tempfile", "shutil"}),
    )
    fileios = _exclusive_imported_names(new_tree, frozenset({"FileIO"}), frozenset({"io"}))
    flag_openers = _imported_names(new_tree, frozenset({"open"}), frozenset({"shelve", "dbm"}))
    modules = _module_aliases(new_tree)
    added_write = any(
        _is_write_statement(own, openers, writers, modules, fileios, flag_openers)
        for own in added_items
    )
    added_path = any(
        _is_path_edit_statement(own, trusted, new_sys, ast.unparse(own)) for own in added_items
    ) or (
        binds_search_path(new_tree)
        and (doc_reference or not all(is_docstring(own) for own in added_items))
    )
    new_path = any(
        _is_path_edit_statement(own, trusted, new_sys, ast.unparse(own)) for _, own in new_items
    )
    new_write = any(
        _is_write_statement(own, openers, writers, modules, fileios, flag_openers)
        for _, own in new_items
    )
    return (added_write and new_path) or (added_path and new_write)

"""Alias tables for the launcher scan (#2095): which names in each candidate file ever refer to a
launcher module, across scopes (union, never overwrite) and across candidate files (fixpoint over
``from helper import s``, star imports, ``import helper; helper.s``, relative and package
re-exports)."""

from __future__ import annotations

import ast
from collections import defaultdict

from cairnwork.candidate_launch_scan import Ctx, Names, dotted, scan_tree


def _add(names: Names, key: str, values: set[str]) -> bool:
    have = names.setdefault(key, set())
    if values <= have:
        return False
    have |= values
    return True


def _resolve(node: ast.ImportFrom, path: str) -> str:
    """Dotted module an ``ImportFrom`` names; relative levels count from the file's package."""
    if not node.level:
        return node.module or ""
    parts = path[:-3].split("/")
    package = parts[:-1]  # a module's package, or an ``__init__``'s own directory
    base = package[: max(len(package) - (node.level - 1), 0)]
    return ".".join([*base, *([node.module] if node.module else [])])


def file_names(tree: ast.AST, path: str, index: dict[str, set[str]]) -> Names:
    """Own-import aliases of one file; every scope feeds one table (a name once bound counts)."""
    names: Names = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                top = a.name.split(".", 1)[0]
                key, full = (a.asname, a.name) if a.asname else (top, top)
                _add(names, key, {full} | {"@" + p for p in index.get(full, ())})
        elif isinstance(node, ast.ImportFrom):
            module = _resolve(node, path)
            for a in node.names:
                if a.name == "*":
                    continue
                bound = {"@" + p for p in index.get(f"{module}.{a.name}".lstrip("."), ())}
                if module and not node.level:
                    bound.add(f"{module}.{a.name}")
                elif node.level and node.module:  # main matched ``.subprocess`` by bare name
                    bound.add(f"{node.module}.{a.name}")
                _add(names, a.asname or a.name, bound)
    return names


def _exports(tree: ast.AST) -> list[str] | None:
    """Literal ``__all__`` (None when absent or not a literal list/tuple of strings)."""
    found: list[str] | None = None
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            if node.value.id == "__all__":
                return None  # ``__all__.append(...)``: not a fixed list
        if isinstance(node, ast.Delete) and any(ast.dump(t).count("__all__") for t in node.targets):
            return None
        targets = []
        if isinstance(node, ast.Assign):
            targets, value = node.targets, node.value
        elif isinstance(node, (ast.AugAssign, ast.AnnAssign)) and node.value is not None:
            targets, value = [node.target], node.value
        else:
            continue
        if not any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets):
            continue
        if not (
            isinstance(value, (ast.List, ast.Tuple))
            and all(isinstance(e, ast.Constant) and isinstance(e.value, str) for e in value.elts)
        ):
            return None  # not literal: every name counts as exported
        found = (found or []) + [e.value for e in value.elts]  # type: ignore[attr-defined]
    return found


def launcher_in_files(trees: dict[str, ast.AST]) -> bool:
    """True when any candidate file holds a launch shape, following module aliases to a fixpoint."""
    index: dict[str, set[str]] = defaultdict(set)
    for path in trees:
        parts = dotted(path).split(".") if dotted(path) else []
        for i in range(len(parts)):
            index[".".join(parts[i:])].add(path)
    files = {p: file_names(t, p, index) for p, t in trees.items()}
    alls = {p: _exports(t) for p, t in trees.items()}
    froms = {p: [n for n in ast.walk(t) if isinstance(n, ast.ImportFrom)] for p, t in trees.items()}
    changed = True
    while changed:
        changed = False
        for path, nodes in froms.items():
            for node in nodes:
                for source in index.get(_resolve(node, path), ()):
                    if source == path:
                        continue
                    table = files[source]
                    for a in node.names:
                        if a.name == "*":
                            listed = alls[source]
                            keys = (
                                [k for k in listed if k in table]
                                if listed is not None
                                else [k for k in table if not k.startswith("_")]
                            )
                            for k in keys:
                                changed |= _add(files[path], k, set(table[k]))
                        elif a.name in table:
                            changed |= _add(files[path], a.asname or a.name, set(table[a.name]))
    ctx = Ctx(files, index)
    return any(scan_tree(t, files[p], ctx) for p, t in trees.items())

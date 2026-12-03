"""Recognize imports of the stdlib string formatter in a parsed source file."""

from __future__ import annotations

import ast
from pathlib import Path

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError, run_git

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


def _dynamic_string_lookup(nodes: list[ast.AST]) -> bool:
    """Whether a module imports string and also looks names up dynamically (getattr and kin)."""
    imports_string = any(
        isinstance(n, ast.Import) and any(a.name == "string" for a in n.names) for n in nodes
    )
    return imports_string and any(
        (isinstance(n, ast.Name) and n.id in {"getattr", "vars", "__import__"})
        or (isinstance(n, ast.Attribute) and n.attr == "__dict__")
        for n in nodes
    )


_MAX_MODULES = 64
_ROOTS = ("", "src/")


def _candidates(tree: ast.AST, path: str, files: frozenset[str]) -> list[str]:
    """Repo files the imports in one parsed module can name (a superset; only real files)."""
    here = str(Path(path).parent)
    here = "" if here == "." else here + "/"
    found: list[str] = []

    def emit(prefix: str, parts: list[str]) -> None:
        for i in range(1, len(parts) + 1):
            base = prefix + "/".join(parts[:i])
            found.extend(f for f in (base + ".py", base + "/__init__.py") if f in files)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                for root in (*_ROOTS, here):
                    emit(root, alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):
            mod = node.module.split(".") if node.module else []
            if node.level:
                pkg = here.rstrip("/").split("/") if here else []
                up = node.level - 1
                if up > len(pkg):
                    continue
                prefix = "/".join(pkg[: len(pkg) - up])
                roots = [prefix + "/" if prefix else ""]
            else:
                roots = [*_ROOTS, here]
            for root in roots:
                if mod:
                    emit(root, mod)
                else:
                    found.extend(f for f in (root + "__init__.py",) if f in files)
                for alias in node.names:
                    if alias.name != "*":
                        emit(root, [*mod, alias.name])
    return found


def reaches_string_formatter(repo: Path, commit: str, path: str, data: bytes) -> bool:
    """Whether the file, or a repo module it imports (transitively), uses the stdlib formatter."""
    try:
        tree = ast.parse(data)
        listing = run_git(repo, "ls-tree", "-r", "--name-only", "-z", commit)
    except (SyntaxError, ValueError, RecursionError, MemoryError, GitCommandError):
        return False
    files = frozenset(listing.split("\0"))
    seen = {path}
    queue = [(path, tree)]
    while queue and len(seen) <= _MAX_MODULES:
        cur, cur_tree = queue.pop(0)
        for mod in _candidates(cur_tree, cur, files):
            if mod in seen or len(seen) > _MAX_MODULES:
                continue
            seen.add(mod)
            try:
                blob = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{mod}")
                sub = ast.parse(blob)
                nodes = list(ast.walk(sub))
                if uses_string_formatter(nodes) or _dynamic_string_lookup(nodes):
                    return True
            except (GitCommandError, ValueError, SyntaxError, RecursionError, MemoryError):
                continue
            queue.append((mod, sub))
    return False

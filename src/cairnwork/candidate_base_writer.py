"""Shadow check for a tree that may write the import path without a changed file saying so (#2045).

A changed module named like something the tests import can replace it once any file in the
candidate tree writes the import path, also when that write sits in unchanged base code and the
changed files carry no path signal. The shadow rule is ``find_shadow_file``'s; this module only
chooses when to run it, which modules to leave out, and adds the import forms it does not read.
"""

from __future__ import annotations

import ast
import posixpath
import re
from pathlib import Path

from cairnwork.candidate_shadow import (
    _IMPORT_CALLS,
    _call_name,
    _indirect_import,
    _module_name,
    _parse_top_level_imports,
    _read_source_blobs,
    _source_batches,
    find_shadow_file,
)
from cairnwork.candidate_stdlib_root import _pythonpath_dirs, _startup_or_path_signal, _tree_paths
from cairnwork.gitcmd import GitCommandError
from cairnwork.test_commit_paths import _keys

_DOCTEST_IMPORT = re.compile(r"^\s*>>>\s+(?:import|from)\s+(\w+)", re.MULTILINE)
_PLUGINS = re.compile(r"pytest_plugins[^\n\[(]*(?:[\[(][^\])]*[\])]|[^\n]*)")
_QUOTED = re.compile(r"['\"]([\w.]+)['\"]")


def base_writer_shadow(
    repo: Path, base: str, candidate: str, test_commit: str | None, changed: dict[str, str]
) -> str | None:
    """Judge a changed module that something imports when the candidate tree may write the import
    path without any changed file saying so (#2045). The shadow check is ``find_shadow_file``'s,
    plus the import forms it does not read (text doctests, ``pytest_plugins`` strings). Members of
    a regular package, the ``src`` / ``lib`` roots and a namespace member that is only imported
    through its package are left out: no path write is needed for them. Unreadable means the tree
    may write the path."""
    try:
        tree = _tree_paths(repo, candidate)
        if _pythonpath_dirs(repo, candidate, tree) == frozenset() and not _startup_or_path_signal(
            repo, tree
        ):
            return None
        top, extra, dynamic = _import_names(repo, tree)
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        tree, top, extra, dynamic = {}, set(), set(), True
    alias = {_py_alias(p): p for p, k in changed.items() if k in ("ADD", "MODIFY")}
    judged = {a: changed[p] for a, p in alias.items() if not _plain_member(a, tree, top | extra)}
    if not judged:
        return None
    named = top | extra
    while judged:
        shadow = find_shadow_file(repo, candidate, test_commit, judged, base_commit=base)
        if not shadow:
            break
        # find_shadow_file also answers "*" when a test imports anything outside its allow-list;
        # a changed module is judged by its own name unless an import is built at run time
        if dynamic or ((n := _module_name(shadow)) and set(_keys(n)) & named):
            return alias.get(shadow, shadow)
        del judged[shadow]
    for path in judged:
        if (n := _module_name(path)) and extra & set(_keys(n)):
            return alias.get(path, path)
    return None


def _py_alias(path: str) -> str:
    """A compiled module or a bytecode-only package marker imports like the ``.py`` of that name."""
    head, _, leaf = path.rpartition("/")
    stem, _, ext = leaf.partition(".")
    if (
        ext.rpartition(".")[2] in ("so", "pyd", "pyc", "pyo")
        and head.rpartition("/")[2] != "__pycache__"
    ):
        return f"{head}/{stem}.py" if head else f"{stem}.py"
    return path


def _plain_member(path: str, tree: dict[str, str], top: set[str]) -> bool:
    """A module no path write is needed for: in a regular package or a ``src`` / ``lib`` root, or
    in a namespace directory that is imported by name while the module's own name is not."""
    parts = path.split("/")
    package = parts[-1] == "__init__.py"
    directory = "/".join(parts[:-2] if package else parts[:-1])
    if directory.casefold() in ("src", "lib") or posixpath.join(directory, "__init__.py") in tree:
        return True
    module = _module_name(path)
    owner = directory.rpartition("/")[2]
    return bool(
        module and owner and set(_keys(owner)) & top and not set(_keys(module)) & (top | {"*"})
    )


def _import_names(repo: Path, tree: dict[str, str]) -> tuple[set[str], set[str], bool]:
    """Top-level names imported by any Python source of the tree, names only text reads (a
    ``>>> import x`` line, an entry of a ``pytest_plugins`` string), and whether a source imports
    by a name it builds at run time."""
    top: set[str] = set()
    extra: set[str] = set()
    dynamic = False
    suffixes = (".py", ".txt", ".rst", ".md")
    kinds = {o: p.casefold() for p, o in tree.items() if p.casefold().endswith(suffixes)}
    for batch in _source_batches(repo, list(kinds)):
        for oid, raw in _read_source_blobs(repo, batch).items():
            text = raw.decode("utf-8", "replace")
            extra.update(_DOCTEST_IMPORT.findall(text))
            if not kinds[oid].endswith(".py"):
                continue
            for plugins in _PLUGINS.findall(text):
                extra.update(n.split(".")[0] for n in _QUOTED.findall(plugins))
            try:
                top.update(_parse_top_level_imports(raw, kinds[oid]))
                dynamic = dynamic or _builds_import_name(ast.parse(raw))
            except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
                continue
    keys = lambda names: {k for n in names for k in _keys(n)}  # noqa: E731
    return keys(top), keys(extra), dynamic


def _builds_import_name(tree: ast.AST) -> bool:
    """An import call whose module name is not a string literal, or an import function taken as a
    value (the shapes ``find_shadow_file`` fails closed on for test files)."""
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if _indirect_import(node, called):
            return True
        if isinstance(node, ast.Call) and _call_name(node.func) in _IMPORT_CALLS:
            first = node.args[0] if node.args else None
            if not (isinstance(first, ast.Constant) and isinstance(first.value, str)):
                return True
    return False

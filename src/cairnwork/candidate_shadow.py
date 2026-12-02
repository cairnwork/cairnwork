"""Find nested module files that can shadow imports used by the candidate's tests (#1065)."""

from __future__ import annotations

import ast
import re
import sys
import warnings
from collections import Counter
from importlib.machinery import all_suffixes
from itertools import chain
from pathlib import Path

from cairnwork import git_read_cap as cap
from cairnwork.candidate_recognise import recognised_test_imports
from cairnwork.candidate_recognise_names import base_roots_from_tree
from cairnwork.candidate_shadow_allow import broken_init_dirs, local_names
from cairnwork.candidate_shadow_scope import tree_has_redirect, tree_is_quiet
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.test_commit_paths import _keys

_OID = re.compile(r"^[0-9a-f]{40}$")
_IMPORT_CALLS = frozenset({"import_module", "__import__", "importorskip"})
_ALWAYS_SHADOW = frozenset(
    {"pytest", "_pytest", "pluggy", "conftest", "py", "iniconfig", "packaging"}
)
_ALWAYS_KEYS = frozenset(key for name in _ALWAYS_SHADOW for key in _keys(name))


def find_shadow_file(
    repo: Path,
    candidate: str,
    test_commit: str | None = None,
    changed: dict[str, str] | None = None,
    base_commit: str | None = None,
) -> str | None:
    """Find the first changed nested file that can shadow a tested import."""
    commits = tuple(
        dict.fromkeys((candidate,) if test_commit is None else (candidate, test_commit))
    )
    always = {key for name in (*sys.stdlib_module_names, *_ALWAYS_SHADOW) for key in _keys(name)}
    changed = changed or {}
    base_roots = _base_roots(repo, base_commit)
    imported: set[str] = set()
    importer_dirs: dict[str, set[str]] = {}
    top_importers: dict[str, set[str]] = {}
    trees: dict[str, tuple[tuple[int, str, str, str], ...]] = {}
    for commit in commits:
        _validate_oid(commit)
        trees[commit] = _tree_entries(repo, commit)
    sources = [
        (commit, path, oid)
        for commit in commits
        for mode, typ, oid, path in trees[commit]
        if _is_source(path)
    ]
    first_path = {oid: path for _, path, oid in reversed(sources)}  # the first path of a blob
    parsed: dict[str, set[str] | None] = {}
    parsed_top: dict[str, set[str]] = {}
    source_bytes: dict[str, bytes] = {}
    tree_paths = [e[3] for tree in trees.values() for e in tree]
    local, local_files = local_names(tree_paths), frozenset(tree_paths)
    for batch in _source_batches(repo, list(first_path)):  # each batch is read and parsed alone
        for oid, raw_blob in _read_source_blobs(repo, batch).items():
            source_bytes[oid] = raw_blob
            try:
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore")
                    parsed[oid] = _parse_imports(raw_blob, first_path[oid], base_roots)
                    parsed_top[oid] = _parse_top_level_imports(raw_blob, first_path[oid])
            except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
                parsed[oid] = None
                parsed_top[oid] = set()
    redirected = tree_has_redirect(source_bytes, first_path, local, local_files)
    for commit, path, oid in sources:
        names = parsed[oid]
        if names is None and path in changed:
            raise ValueError(f"{commit}:{path} could not be parsed")
        dir_name = path.rpartition("/")[0]
        for raw_name in names or ():
            imported.update(_keys(raw_name))
        for raw_top in parsed_top.get(oid, set()):
            for top_name in _keys(raw_top):
                top_importers.setdefault(top_name, set()).add(dir_name)  # blocks the exemption
            if path not in changed:  # grants it: stays casefold-only, a wider key would exempt more
                importer_dirs.setdefault(raw_top.casefold(), set()).add(dir_name)
    paths = tuple(path for _, _, _, path in trees[candidate])
    counts: Counter[str] = Counter(
        key
        for path in paths
        if (name := _module_name(path)) is not None
        for key in set(_keys(name))
    )
    init_dirs = {
        p.rpartition("/")[0]
        for p in paths
        if p.rsplit("/", 1)[-1] == "__init__.py" and changed.get(p) != "ADD"
    }
    init_dirs -= broken_init_dirs([[e[3] for e in tree] for tree in trees.values()])
    quiet = tree_is_quiet(repo, base_commit, candidate, changed, chain(*trees.values()), redirected)
    for path in sorted(changed):
        if _is_shadow(
            path, changed, always, imported, counts, init_dirs, importer_dirs, top_importers, quiet
        ):
            return path
    return None


def _base_roots(repo: Path, base_commit: str | None) -> frozenset[str]:
    if base_commit is None:
        return frozenset()
    try:
        return base_roots_from_tree(_tree_entries(repo, base_commit))
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return frozenset()


def _is_shadow(
    path: str,
    changed: dict[str, str],
    always: set[str],
    imported: set[str],
    counts: Counter[str],
    init_dirs: set[str],
    importer_dirs: dict[str, set[str]],
    top_importers: dict[str, set[str]],
    quiet: bool = False,
) -> bool:
    """Whether one changed path can shadow an imported module (#1065, #1148).

    ``quiet``: the change set and the whole tree hold no path write or import-root setting (#1948),
    so a modified member of a regular package that only repeats a standard-library name or its
    own package's name is not a shadow."""
    depth = path.count("/") - (
        path.casefold().endswith("/__init__.py") or path.casefold() == "__init__.py"
    )
    if depth < 1 or not (module := _module_name(path)):  # root modules import as themselves
        return False
    added = changed[path] == "ADD"
    if quiet and _package_member_edit(path, module, changed, init_dirs, always, imported):
        return False
    return bool(
        bool(set(_keys(module)) & always)
        or (
            (bool(set(_keys(module)) & imported) or "*" in imported)
            and (
                added
                or (
                    not (quiet and _member_edit(path, changed, init_dirs))
                    and any(counts[key] > 1 for key in _keys(module))
                )
                or not _already_importable(path, module, init_dirs, importer_dirs, top_importers)
            )
        )
    )


def _member_edit(path: str, changed: dict[str, str], init_dirs: set[str]) -> bool:
    """A quiet-tree package member is safe only when no same-named package copy exists (#1941)."""
    dir_path, _, leaf = path.rpartition("/")
    parent = dir_path.rpartition("/")[0] if leaf == "__init__.py" else dir_path
    if changed[path] != "MODIFY" or parent not in init_dirs:
        return False
    package = dir_path.rsplit("/", 1)[-1]
    return sum(directory.rsplit("/", 1)[-1] == package for directory in init_dirs) == 1


def _package_member_edit(
    path: str,
    module: str,
    changed: dict[str, str],
    init_dirs: set[str],
    always: set[str],
    imported: set[str],
) -> bool:
    """A MODIFY of ``name.py`` (or ``name/__init__.py``) inside a regular package of the base whose
    name is a standard-library name (never a pytest-family one), or is the package's own name
    while no import is dynamic: imported as ``pkg.name``, it replaces nothing (#1948 SH1, SH2)."""
    if changed[path] != "MODIFY":
        return False
    dir_path, _, leaf = path.rpartition("/")
    is_init = leaf == "__init__.py"
    if not (leaf == "__init__.py" or leaf.endswith(".py")) or leaf != leaf.casefold():
        return False
    parent = dir_path.rpartition("/")[0] if is_init else dir_path
    if parent not in init_dirs:
        return False
    keys = set(_keys(module))
    if keys & always:
        return not keys & _ALWAYS_KEYS
    own = not is_init and dir_path.rsplit("/", 1)[-1].casefold() == module
    return own and "*" not in imported


def _already_importable(
    path: str,
    module: str,
    init_dirs: set[str],
    importer_dirs: dict[str, set[str]],
    top_importers: dict[str, set[str]],
) -> bool:
    """Whether a modified module was already importable without a path redirect (#1148)."""
    dir_path = path.rpartition("/")[0]
    is_init = path.rsplit("/", 1)[-1] == "__init__.py"
    pkg_dir = dir_path.rpartition("/")[0] if is_init else dir_path
    if pkg_dir in {"src", "lib"}:
        return True
    top_dirs = set().union(*(top_importers.get(key, set()) for key in _keys(module)))
    if pkg_dir in init_dirs and not (top_dirs - {dir_path}):
        return True
    return pkg_dir in importer_dirs.get(module, ())


def _validate_oid(commit: str) -> None:
    if not _OID.fullmatch(commit):
        raise ValueError("commit must be a full 40-character object id")


def _tree_entries(repo: Path, commit: str) -> tuple[tuple[int, str, str, str], ...]:
    raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
    entries = []
    for item in raw.split(b"\0"):
        if not item:
            continue
        header, path = item.split(b"\t", 1)
        mode, typ, oid = header.split(b" ")
        entries.append(
            (
                int(mode, 8),
                typ.decode("ascii"),
                oid.decode("ascii"),
                path.decode("utf-8", "surrogateescape"),
            )
        )
    return tuple(entries)


_BATCH_RECORD_OVERHEAD = 128  # header line plus newline per object, with slack


def _source_batches(repo: Path, oids: list[str]) -> list[list[str]]:
    """Split the objects into batches that each fit under the read cap (#1515).

    Sizes come from ``cat-file --batch-check``; one object past the cap is refused, the rest are
    read batch by batch so only a single blob over the cap, not a large tree, is unreadable."""
    if not oids:
        return []
    limit = cap.MAX_GIT_READ
    raw = read_git_bytes(
        repo, "cat-file", "--batch-check", stdin="".join(f"{oid}\n" for oid in oids).encode()
    )
    lines = raw.split(b"\n")
    if len(lines) != len(oids) + 1 or lines[-1]:
        raise GitCommandError("git cat-file --batch-check returned unexpected data")
    batches: list[list[str]] = [[]]
    used = 0
    for oid, line in zip(oids, lines, strict=False):
        head = line.split()
        if len(head) != 3 or head[0] != oid.encode() or head[1] != b"blob" or not head[2].isdigit():
            raise GitCommandError("git cat-file did not return a blob")
        cost = int(head[2]) + _BATCH_RECORD_OVERHEAD
        if cost > limit:
            raise GitCommandError(f"git blob is over {limit} bytes")
        if used + cost > limit and batches[-1]:
            batches.append([])
            used = 0
        batches[-1].append(oid)
        used += cost
    return batches


def _read_source_blobs(repo: Path, sources: list) -> dict[str, bytes]:
    """Read each distinct source object in one batch; malformed or missing records fail closed.

    ``sources`` is a list of (commit, path, oid) tuples or of bare oids."""
    oids = list(dict.fromkeys(x if isinstance(x, str) else x[2] for x in sources))
    if not oids:
        return {}
    raw = read_git_bytes(
        repo, "cat-file", "--batch", stdin="".join(f"{oid}\n" for oid in oids).encode()
    )
    blobs: dict[str, bytes] = {}
    pos = 0
    for oid in oids:
        end = raw.find(b"\n", pos)
        header = raw[pos:end].split() if end >= 0 else []
        if (
            len(header) != 3
            or header[0] != oid.encode()
            or header[1] != b"blob"
            or not header[2].isdigit()
        ):
            raise GitCommandError("git cat-file did not return a blob")
        start, stop = end + 1, end + 1 + int(header[2])
        if stop >= len(raw) or raw[stop : stop + 1] != b"\n":
            raise GitCommandError("git cat-file returned a truncated blob")
        blobs[oid] = raw[start:stop]
        pos = stop + 1
    if pos != len(raw):
        raise GitCommandError("git cat-file returned unexpected data")
    return blobs


def _is_source(path: str) -> bool:
    return path.casefold().endswith(".py")


def _parse_imports(raw: bytes, path: str, base_roots: frozenset[str] = frozenset()) -> set[str]:
    """Names one file imports; raises when it cannot be parsed (the caller treats that as None)."""
    tree = ast.parse(raw, filename=path)
    names: set[str] = set()
    if _is_test_file(path):
        names.update(recognised_test_imports(tree, base_roots))
    called = {id(n.func) for n in ast.walk(tree) if isinstance(n, ast.Call)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(part for alias in node.names for part in alias.name.split("."))
        elif isinstance(node, ast.ImportFrom):  # relative too: from . import helper
            names.update((node.module or "").split("."))  # a submodule can be redirected
            names.update(alias.name for alias in node.names if alias.name != "*")
        elif _is_test_file(path) and _indirect_import(node, called):
            continue  # the recogniser above handles these uses, including aliases
        elif isinstance(node, ast.Call) and _call_name(node.func) in _IMPORT_CALLS:
            named = (k.value for k in node.keywords if k.arg in {"name", "modname"})
            args = (*node.args[:1], *named)
            unknown = any(k.arg is None for k in node.keywords) or not args
            for arg in args:  # import_module("x.y"), __import__, importorskip
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    names.update(arg.value.lstrip(".").split("."))
                elif _is_test_file(path):
                    unknown = True
            if unknown and _is_test_file(path):
                names.add("*")  # a dynamic test import fails closed for every nested file
    names.discard("")
    return names


_IMPORT_ROUTES = frozenset({"runpy", "pkgutil", "resolve_name", "run_module", "run_path"})


def _indirect_import(node: ast.AST, called: set[int]) -> bool:
    """A dynamic import not written as a direct ``import_module(...)`` call: the import function
    taken as a value or by ``getattr``, or the runpy/pkgutil routes."""
    name = node.id if isinstance(node, ast.Name) else getattr(node, "attr", None)
    if isinstance(node, (ast.Name, ast.Attribute)) and name is not None:
        return name in _IMPORT_ROUTES or (name in _IMPORT_CALLS and id(node) not in called)
    if isinstance(node, ast.Call) and _call_name(node.func) == "getattr" and len(node.args) >= 2:
        owner, attr = node.args[0], node.args[1]
        if isinstance(attr, ast.Constant) and isinstance(attr.value, str):
            return attr.value in _IMPORT_ROUTES | _IMPORT_CALLS
        return isinstance(owner, ast.Name) and owner.id in {"importlib", "builtins"}
    return False


def _is_test_file(path: str) -> bool:
    """Whether a source path follows the repository's conventional test-file names."""
    parts = path.split("/")
    leaf = parts[-1]
    return (
        any(part in {"test", "tests"} for part in parts[:-1])
        or leaf.startswith("test_")
        or leaf.endswith("_test.py")
        or leaf == "conftest.py"
    )


def _parse_top_level_imports(raw: bytes, path: str) -> set[str]:
    """Top-level module names one file imports as a top-level module (#1148)."""
    tree = ast.parse(raw, filename=path)
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.add(node.module.split(".", 1)[0])
        elif isinstance(node, ast.Call) and _call_name(node.func) in _IMPORT_CALLS:
            named = (k.value for k in node.keywords if k.arg in {"name", "modname"})
            for arg in (*node.args[:1], *named):  # import_module("foo") is a top-level import
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    if not arg.value.startswith("."):
                        names.add(arg.value.split(".", 1)[0])
    names.discard("")
    return names


def _call_name(func: ast.expr) -> str:
    return func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")


def _module_name(path: str) -> str | None:
    """The importable name a tree file provides: a module stem or a package directory."""
    name = path.rsplit("/", 1)[-1].casefold()  # compared case-insensitively: fail closed
    if set(_keys(name)) & set(_keys("__init__.py")):
        parts = path.casefold().split("/")
        return parts[-2] if len(parts) > 1 else None
    for suffix in sorted(all_suffixes(), key=len, reverse=True):  # .py, .pyc, extension modules
        if name.endswith(suffix) and len(name) > len(suffix):
            return name[: -len(suffix)]
    return None

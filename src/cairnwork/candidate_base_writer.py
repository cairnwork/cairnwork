"""Shadow check for a tree that may put a directory on the import path (#2045).

A changed module whose top-level importable name, under a directory that is an import root, is a
standard-library name or a name a test run can import can replace that import. Which directories
are roots: ``candidate_path_roots``. Which names a test run reaches: ``candidate_test_names``.
There are no directory exemptions: only the module that already is the package marker's member,
and a name that fills an import nothing provides (not standard library, no module of that name in
the base tree, not a declared dependency) are let through. Unreadable means the tree may write
the path and the tests may import any name."""

from __future__ import annotations

import posixpath
import sys
from pathlib import Path

from cairnwork.candidate_installed import Installed
from cairnwork.candidate_path_roots import Roots, declared_dependencies, explicit_roots
from cairnwork.candidate_shadow import _module_name
from cairnwork.candidate_stdlib_root import _NAMES, _tree_paths
from cairnwork.candidate_test_names import TestNames, directory_root, test_reachable_names
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.test_commit_paths import _keys

_OPEN = (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError)
_STD = frozenset(k for n in (*_NAMES, *sys.stdlib_module_names) for k in _keys(n.casefold()))


def base_writer_shadow(
    repo: Path, base: str, candidate: str, test_commit: str | None, changed: dict[str, str]
) -> str | None:
    """The first changed module that shadows a standard-library name or a name the tests can
    import under an import root of the candidate tree, else None."""
    try:
        tree = _tree_paths(repo, candidate)
        trees = [tree] + ([_tree_paths(repo, test_commit)] if test_commit else [])
        base_tree = _tree_paths(repo, base)
        names = test_reachable_names(repo, trees)
        roots = explicit_roots(repo, candidate, tree)
        deps, deps_open = declared_dependencies(repo, candidate, tree)
        links = _symlinks(repo, candidate)
        _follow_root_links(roots, links)
        active = _base_active_roots(repo, base, base_tree)
    except _OPEN:
        links = {}
        tree, base_tree, names, roots, deps, deps_open = (
            {},
            {},
            TestNames(dynamic=True),
            Roots(wide=True),
            set(),
            True,
        )
        active = Roots(wide=True)
    implicit = {""} | {directory_root(d, tree) for d in names.test_dirs}
    packages = {
        p.rpartition("/")[0].casefold()
        for p in tree
        if p.rsplit("/", 1)[-1].startswith("__init__.")
    }
    installed = Installed(names.named)
    present = _present_names(base_tree)
    lower = {p.casefold() for p in base_tree}
    for path, kind in changed.items():
        if kind not in ("ADD", "MODIFY"):
            continue
        if path in links:  # a link is a module or a root whatever its name looks like
            if roots.wide or path.casefold() in roots.explicit:
                return path
            alias = _py_alias(path)
            if _module_name(alias) is None:
                alias = path + ".py"
        else:
            alias = _py_alias(path)
        for root, explicit in _applicable(alias, roots, implicit):
            if not explicit and kind != "ADD":
                continue  # editing the module that already sits in an implicit root is normal
            if kind == "MODIFY" and _already_active(root, active):
                continue  # the module already sat in a root every test run uses: no new shadow
            name = _top_name(alias, root, lower, packages)
            if name and _collides(alias, root, name, names, present, (deps, deps_open), installed):
                return path
    return None


def _symlinks(repo: Path, commit: str) -> dict[str, str]:
    """Path -> link target of every symbolic link in the tree."""
    out: dict[str, str] = {}
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item.startswith(b"120000 "):
            header, path = item.split(b"\t", 1)
            blob = read_git_bytes(repo, "cat-file", "blob", header.split(b" ")[2].decode("ascii"))
            out[path.decode("utf-8", "surrogateescape")] = blob.decode("utf-8", "surrogateescape")
    return out


def _follow_root_links(roots: Roots, links: dict[str, str]) -> None:
    """A root that is a link, or lies below one, puts the directory the link points at on the
    path too."""
    for _ in range(64):
        before = set(roots.explicit)
        for root in before:
            for path, target in links.items():
                key = path.casefold()
                if root == key or root.startswith(key + "/"):
                    parent = path.rpartition("/")[0]
                    new = posixpath.normpath(posixpath.join(parent, target) + root[len(key) :])
                    roots.explicit.add(new.casefold())
        if roots.explicit == before:
            return
    roots.wide = True  # a chain this long is not followed: any directory may be a root


def _base_active_roots(repo: Path, base: str, base_tree: dict[str, str]) -> Roots:
    """Roots the base tree has in every test run: settings, tox env, test and conftest writers."""
    return explicit_roots(repo, base, base_tree, active_only=True)


def _already_active(root: str, active: Roots) -> bool:
    return not active.wide and root.casefold() in active.explicit


def _applicable(path: str, roots: Roots, implicit: set[str]):
    parts = path.split("/")[:-1]
    ancestors = ["/".join(parts[:i]) for i in range(len(parts) + 1)]
    for directory in ancestors:
        key = directory.casefold()
        if roots.wide or key in roots.explicit:
            yield directory, True
        elif key in {d.casefold() for d in implicit}:
            yield directory, False


def _top_name(path: str, root: str, base_lower: set[str], packages: set[str]) -> str | None:
    rest = path if not root else path[len(root) + 1 :]
    parts = rest.split("/")
    if parts[0].startswith("__init__."):
        return None
    if len(parts) == 1:
        return _module_name(path)
    marker = posixpath.join(root, parts[0], "__init__.py")
    if marker.casefold() in base_lower and path != marker:
        return None  # a member of a package that already is the top-level name
    if posixpath.join(root, parts[0]).casefold() not in packages:
        return None  # a directory with no package marker is a namespace part: it replaces nothing
    return parts[0].casefold()


def _collides(
    path: str,
    root: str,
    name: str,
    names: TestNames,
    present: dict[str, set[str]],
    declared: tuple[set[str], bool],
    installed: Installed,
) -> bool:
    deps, deps_open = declared
    keys = set(_keys(name))
    if keys & _STD or names.dynamic or keys & installed.transitive:
        return True
    if not keys & names.named:
        return False
    if keys & names.strict:
        return True  # an installed plugin has no file in the tree to show it exists
    if deps_open or any(k.replace("-", "_").replace(".", "_") in deps for k in keys):
        return True
    if any(installed.installed(k) or installed.dists(k) & deps for k in keys):
        return True  # a package that is installed under another name, or that no file declares
    # the same name provided anywhere else in the base tree (not the module itself, not the
    # package it is a member of): a second provider, so this one can replace it
    own = {posixpath.join(root, name).casefold()}
    parts = path.casefold().split("/")[:-1]
    own |= {"/".join(parts[:i]) for i in range(1, len(parts) + 1)}
    return any(present.get(k, set()) - own for k in keys)


def _present_names(base_tree: dict[str, str]) -> dict[str, set[str]]:
    """Top-level-capable names the base tree provides: key -> the paths (a directory, or a module
    without its suffix) that provide them."""
    out: dict[str, set[str]] = {}
    for path in base_tree:
        parts = path.split("/")
        for i, part in enumerate(parts[:-1]):
            for key in _keys(part):
                out.setdefault(key, set()).add("/".join(parts[: i + 1]).casefold())
        if (module := _module_name(path)) is not None and parts[-1].split(".")[0] != "__init__":
            full = "/".join([*parts[:-1], module]).casefold()
            for key in _keys(module):
                out.setdefault(key, set()).add(full)
    return out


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

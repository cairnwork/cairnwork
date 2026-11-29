"""A changed module inside a regular package cannot replace a standard-library module (#1966).

``pkg/html.py`` is imported as ``pkg.html``; only a directory on the search path makes a bare
``html`` resolve to it. The shadow check may therefore let such a file through, but only in this
narrow shape, and anything unusual is refused (fail closed):

* the leaf is a lowercase ASCII ``.py`` module, not ``__init__``, ``__main__`` or ``conftest``;
* every path part is plain lowercase ASCII (no ``.``/``..`` part, no backslash, no case or Unicode
  variant), and no directory part is named like a standard-library or pytest-family module;
* the directories above the file form a chain that starts directly below a known import root (the
  repository root, or ``src`` / ``lib``) and every one of them holds a regular ``__init__.py``
  that already exists in the base (a candidate-added marker is not trusted);
* neither the file nor any prefix of its path is a symbolic link.

The file's own content is still scanned for path signals by the caller; this only answers whether
the name alone can shadow."""

from __future__ import annotations

import re
from collections.abc import Collection, Mapping

_PART = re.compile(r"[a-z0-9_]+")
_LEAF = re.compile(r"[a-z0-9_]+\.py")
_NOT_MODULES = frozenset({"__init__", "__main__", "conftest"})
_ROOT_DIRS = frozenset({"src", "lib"})
_REGULAR = frozenset({0o100644, 0o100755})
_SYMLINK = 0o120000


def packaged_submodule(
    path: str,
    modes: Mapping[str, int],
    base_init_dirs: Collection[str],
    reserved: Collection[str],
) -> bool:
    """Whether ``path`` is a module of a regular package below a known import root.

    ``modes`` maps every candidate-tree path to its git mode; ``base_init_dirs`` holds the
    directories whose ``__init__.py`` already existed in the base; ``reserved`` holds the
    lower-case names (standard library, pytest family) no directory part may use."""
    parts = path.split("/")
    *dirs, leaf = parts
    if len(dirs) < 1 or not _LEAF.fullmatch(leaf) or leaf[:-3] in _NOT_MODULES:
        return False
    if not all(_PART.fullmatch(d) for d in dirs) or any(d in reserved for d in dirs):
        return False
    if modes.get(path) not in _REGULAR:
        return False
    if any(modes.get("/".join(parts[:i])) == _SYMLINK for i in range(1, len(parts))):
        return False
    chain = dirs[1:] if dirs[0] in _ROOT_DIRS else dirs  # the root directory is not a package
    if not chain:
        return False
    start = len(dirs) - len(chain)
    for i in range(start, len(dirs)):
        pkg = "/".join(dirs[: i + 1])
        if pkg not in base_init_dirs or modes.get(f"{pkg}/__init__.py") not in _REGULAR:
            return False
    return True


def pkg_exempt(
    path: str,
    modes: Mapping[str, int],
    base_init_dirs: Collection[str],
    always: Collection[str],
    imported: Collection[str],
    fixed_names: Collection[str] = (),
) -> bool:
    """Whether the shadow check may skip ``path`` (#1966): a package module whose name is on the
    shadow list and also in ``fixed_names`` (``candidate_stdlib_root._NAMES``, the fixed list that
    backs this check when a path signal exists; a name only the running interpreter lists stays
    refused, and no list means no exemption), and that no source file imports, because a run with
    the package directory as working directory would resolve a bare import to the file. A path
    signal anywhere in the tree is refused by ``candidate_stdlib_root`` itself."""
    from cairnwork.test_commit_paths import _keys

    name = path.rsplit("/", 1)[-1][:-3]
    keys = set(_keys(name))
    if not keys & set(always) or name not in fixed_names:
        return False
    if keys & set(imported) or "*" in imported:
        return False
    return packaged_submodule(path, modes, base_init_dirs, always)

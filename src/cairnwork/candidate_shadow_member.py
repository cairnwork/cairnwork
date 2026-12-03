"""Checks for package member edits whose import path is ambiguous."""

from __future__ import annotations

import posixpath
import unicodedata
from pathlib import Path

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.test_commit_paths import _keys

_SYMLINK = 0o120000
_ALWAYS_SHADOW = frozenset(
    {"pytest", "_pytest", "pluggy", "conftest", "py", "iniconfig", "packaging"}
)
_ALWAYS_KEYS = frozenset(key for name in _ALWAYS_SHADOW for key in _keys(name))


def tree_layout(
    trees: dict[str, tuple[tuple[int, str, str, str], ...]],
) -> tuple[set[str], tuple[tuple[int, str, str, str], ...]]:
    """Return every directory represented by the trees and their entries."""
    entries = tuple(entry for tree in trees.values() for entry in tree)
    directories = {""}
    for _, _, _, path in entries:
        parts = path.split("/")[:-1]
        directories.update("/".join(parts[:index]) for index in range(1, len(parts) + 1))
    return directories, entries


def member_edit(
    path: str,
    changed: dict[str, str],
    init_dirs: set[str],
    imported: set[str] | None = None,
    directories: set[str] | None = None,
    repo: Path | None = None,
    entries: tuple[tuple[int, str, str, str], ...] = (),
) -> bool:
    """Allow only a unique, imported regular-package member with an unaliased path."""
    dir_path, _, leaf = path.rpartition("/")
    parent = dir_path.rpartition("/")[0] if leaf == "__init__.py" else dir_path
    if changed[path] != "MODIFY" or parent not in init_dirs:
        return False
    package = dir_path.rsplit("/", 1)[-1]
    if imported is not None and package not in imported:
        return False
    dirs = directories if directories is not None else init_dirs
    package_key = _name_key(package)
    same_named = [
        directory for directory in dirs if _name_key(directory.rsplit("/", 1)[-1]) == package_key
    ]
    if len(same_named) != 1 or _name_key(same_named[0]) != _name_key(dir_path):
        return False
    if any(_name_key(name.rsplit("/", 1)[-1]) == package_key for name in _symlink_names(entries)):
        return False
    return repo is None or safe_member_path(repo, entries, path, dir_path)


def _symlink_names(entries: tuple[tuple[int, str, str, str], ...]) -> set[str]:
    return {name for mode, _, _, name in entries if mode == _SYMLINK}


def package_member_edit(
    path: str,
    module: str,
    changed: dict[str, str],
    init_dirs: set[str],
    always: set[str],
    imported: set[str],
) -> bool:
    """Keep the #1948 package-member exemption for safe stdlib and own-package names."""
    if changed[path] != "MODIFY":
        return False
    directory, _, leaf = path.rpartition("/")
    is_init = leaf == "__init__.py"
    if leaf != "__init__.py" and (not leaf.endswith(".py") or leaf != leaf.casefold()):
        return False
    parent = directory.rpartition("/")[0] if is_init else directory
    if parent not in init_dirs:
        return False
    keys = set(_keys(module))
    if keys & always:
        return not keys & _ALWAYS_KEYS
    own = not is_init and directory.rsplit("/", 1)[-1].casefold() == module
    return own and "*" not in imported


def safe_member_path(
    repo: Path,
    entries: tuple[tuple[int, str, str, str], ...],
    path: str,
    package_dir: str,
) -> bool:
    """Reject member exemptions when symlinks reach the file, package, or an ancestor."""
    links = {
        name: read_git_bytes(repo, "cat-file", "blob", oid).decode("utf-8", "surrogateescape")
        for mode, _, oid, name in entries
        if mode == _SYMLINK
    }
    if any(path == link or path.startswith(link + "/") for link in links):
        return False
    ancestors = {""}
    current = package_dir
    while current:
        ancestors.add(current)
        current = current.rpartition("/")[0]
    for link, target in links.items():
        resolved = _resolve_link(link, target, links)
        if _name_key(resolved) == _name_key(path) or _name_key(resolved) in {
            _name_key(ancestor) for ancestor in ancestors
        }:
            return False
    return True


def _name_key(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def _resolve_link(link: str, target: str, links: dict[str, str]) -> str:
    """Resolve a link target through other tree links without following filesystem paths."""
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(link), target))
    normalized_links = {_name_key(name): (name, value) for name, value in links.items()}
    for _ in range(len(links) + 1):
        prefix = next(
            (
                (name, value)
                for key, (name, value) in sorted(
                    normalized_links.items(), key=lambda item: len(item[0]), reverse=True
                )
                if _name_key(resolved) == key or _name_key(resolved).startswith(key + "/")
            ),
            None,
        )
        if prefix is None:
            return resolved
        name, value = prefix
        tail = "/".join(resolved.split("/")[len(name.split("/")) :])
        resolved = posixpath.normpath(posixpath.join(posixpath.dirname(name), value, tail))
    return ""  # a cycle or overlong chain fails closed at the repository root

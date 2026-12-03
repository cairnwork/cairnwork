"""Verifier-read-surface rules for the #1941 quiet-tree exemption."""

from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from cairnwork.candidate_shadow_member import _name_key
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config import PytestConfigError, base_settings

_PYTHON_STARTUP = frozenset({"sitecustomize.py", "usercustomize.py"})


def strict_tree_signal(
    repo: Path, base_commit: str | None, entries: Iterable[tuple[int, str, str, str]]
) -> bool:
    """Refuse files that Python/pytest can load and unsafe settings the verifier retains."""
    paths = tuple(path for _, _, _, path in entries)
    if _has_directory_alias(paths):
        return True
    if any(_unsafe_read_path(path) for path in paths):
        return True
    try:
        settings = base_settings(repo, base_commit)
    except (PytestConfigError, GitCommandError, OSError, ValueError):
        return True
    return bool(settings.pythonpath) or settings.import_mode not in {None, "prepend"}


def _has_directory_alias(paths: tuple[str, ...]) -> bool:
    """Reject casefold/NFKC aliases among represented directory paths."""
    original_by_key: dict[str, str] = {}
    for path in paths:
        parts = path.split("/")[:-1]
        for index in range(1, len(parts) + 1):
            directory = "/".join(parts[:index])
            key = _name_key(directory)
            if key in original_by_key and original_by_key[key] != directory:
                return True
            original_by_key[key] = directory
    return False


def _unsafe_read_path(path: str) -> bool:
    """Paths in checkout that can affect Python startup, pytest collection, or plugin loading."""
    parts = tuple(_name_key(part) for part in path.split("/"))
    leaf = parts[-1]
    return (
        leaf.endswith(".pth")
        or leaf in _PYTHON_STARTUP
        or any(
            part.endswith((".egg-info", ".dist-info", ".egg-link"))
            or part.startswith("__editable__")
            for part in parts
        )
    )

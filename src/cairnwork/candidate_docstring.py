"""A docstring is prose only while nothing in the tree can read it (#1941, review of #2000).

A docstring without a doctest prompt binds and calls nothing, but it lives on as ``__doc__`` and a
string executor (``timeit``, ``cProfile``, ``profile``, ``pdb``, ``exec``) can run it. So it counts
as inert only when no Python file of the candidate tree or the test tree names a docstring reader
or reaches an attribute by a computed name. The scan is by text, so a name split across strings
still leaves the strict reading (the reading main had before #1941)."""

from __future__ import annotations

from pathlib import Path

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError, run_git_bytes

# A docstring reader, or a way to reach one without writing its name.
_READERS = tuple(
    word.encode()
    for word in (
        "__doc__",
        "getdoc",
        "get_docstring",
        "render_doc",
        "pydoc",
        "docstring",
        "getattr",
        "vars(",
        "__dict__",
        "__getattribute__",
        "__getattr__",
        "inspect",
        "__annotations__",
    )
)


def tree_reads_docstrings(repo: Path, commits: list[str]) -> bool:
    """True when a Python file of any of ``commits`` could read a docstring. Fails closed: a tree
    or blob that cannot be read counts as reading."""
    try:
        for commit in commits:
            listing = run_git_bytes(repo, "ls-tree", "-r", "-z", "--name-only", commit)
            for raw in listing.split(b"\0"):
                if not raw.endswith(b".py"):
                    continue
                path = raw.decode("utf-8", "surrogateescape")
                blob = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
                if any(word in blob for word in _READERS):
                    return True
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return True
    return False

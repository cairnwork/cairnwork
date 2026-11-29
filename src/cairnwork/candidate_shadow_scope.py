"""Whether a candidate adds a path-redirect statement anywhere (#1948 SH1, SH2).

``candidate_shadow`` judges a modified module that is named like a standard-library module, or
like its own package, as a shadow whenever a changed file carries a path signal. The signal alone
is not a redirect: a comment or an unchanged ``import subprocess`` already in the base puts no
directory on ``sys.path``. A module in a regular package can only replace another module when
something puts its directory first on the search path, so the exemption there needs the change set
itself to add, remove or move no statement that names a path word, to call no helper that does,
and to touch no file that could name a search path other than Python source and plain documents.
Anything unreadable, unparseable or of another change type counts as a possible redirect.
"""

from __future__ import annotations

from pathlib import Path

from cairnwork.candidate_statements import machinery_changed
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.sys_path_names import PATH_WORDS

_WORDS = tuple(word.encode() for word in PATH_WORDS)
_PLAIN = (".md", ".rst", ".txt")


def inherited_signals_only(
    repo: Path, base_commit: str | None, candidate: str, changed: dict[str, str]
) -> bool:
    """True when no changed file adds, removes or moves a statement that names a path word.

    Without a base commit nothing can be compared, so the answer is False (no exemption)."""
    if base_commit is None:
        return False
    try:
        for path, kind in changed.items():
            low = path.casefold()
            if not low.endswith(".py"):
                if low.endswith(_PLAIN):
                    continue
                return False
            if kind not in {"ADD", "MODIFY", "DELETE"}:
                return False
            new = b"" if kind == "DELETE" else _blob(repo, candidate, path)
            old = None if kind == "ADD" else _blob(repo, base_commit, path)
            if machinery_changed(old, new, _WORDS, _WORDS, frozenset()):
                return False
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return False
    return True


def _blob(repo: Path, commit: str, path: str) -> bytes:
    return read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")

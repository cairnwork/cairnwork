"""Which ``private`` and ``private/run`` directories ``run_scrub`` may delete or seal (Issue #392).

Nothing is deleted or chmod'd unless ``lstat`` shows a real directory (never a symlink), its
``realpath`` is strictly inside the run root, and the private directory's name is one ``mkdtemp``
makes (``<checkout>.<8 chars>``). The removals that must not end a run are here too.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
import sys
from contextlib import suppress
from pathlib import Path

# tempfile.mkdtemp(prefix=f"{checkout.name}.") appends 8 chars from [a-z0-9_]. checkout.name
# (<attempt>-x-v<16 digits>, or {run_id}-vbb) has no dot, so a private dir has exactly one,
# before that suffix.
_PRIVATE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,160}\.[a-z0-9_]{8}$")


def _shown(path: Path) -> str:
    """Escape C0 and DEL so displayed paths cannot inject terminal control characters."""
    return "".join(
        f"\\x{ord(char):02x}" if ord(char) < 0x20 or ord(char) == 0x7F else char
        for char in str(path)
    )


def _real_dir(path: Path) -> Path | None:
    """Resolved path if ``path`` itself is a directory. A symlink is None: never follow it."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode) or not stat.S_ISDIR(info.st_mode):
        return None
    return Path(os.path.realpath(path))


def _private_name(name: str) -> bool:
    return _PRIVATE_NAME.fullmatch(name) is not None


def run_tree_ok(private: Path, root: Path) -> bool:
    """True when ``private`` and ``private/run`` may be deleted.

    Both must be real directories (not symlinks), ``private`` a direct child of ``root`` by
    realpath, ``run`` a direct child of ``private``, and the name a private-dir name.
    """
    base, own = _real_dir(root), _real_dir(private)
    scratch = _real_dir(private / "run")
    if not (base and own and scratch and _private_name(private.name)):
        return False
    if scratch.name != "run" or own.name != private.name:
        return False
    return own.parent == base and scratch.parent == own


def seal_private(private: Path, root: Path) -> None:
    """chmod ``private`` to 0700 through a no-follow directory fd. A symlink is left alone."""
    base, own = _real_dir(root), _real_dir(private)
    if not (base and own and _private_name(private.name) and own.parent == base):
        return
    fd = os.open(private, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def root_problem(root: Path) -> str | None:
    """Why a run root is unsafe, or None (#437 E): ``rmtree(root/private/run)`` follows a swapped
    ``private`` link, so the root must be this user's and not writable by group or others."""
    try:
        info = os.lstat(root)
    except OSError as exc:
        return f"cannot be examined: {exc}"
    if info.st_uid != os.getuid():
        return f"is not owned by this user (owner uid {info.st_uid})"
    if info.st_mode & 0o022:
        return (
            f"is writable by group or others (mode {stat.S_IMODE(info.st_mode):o}; chmod g-w,o-w)"
        )
    return None


def remove_tree(path: Path) -> None:
    """Remove what can be removed. A tree too deep for a Python that walks by recursion stays: it
    must not end the run or the clean-up of the others. What stays keeps the attempt's marker
    (``verify_parts.drop_marker``, and ``cleanup`` looks for itself)."""
    with suppress(RecursionError):
        shutil.rmtree(path, ignore_errors=True)


def discard_runs(runs) -> None:
    """Remove the private directories of ``runs`` whose results are read and are no evidence for
    Core. All but ``run/`` goes first: the logs can show hidden tests, and a ``run/`` that is too
    deep would end the removal before it reaches them (``close_private`` has named that one).
    A private directory that still stays, for a reason outside ``run/``, is named on stderr."""
    for run in runs:
        private = Path(run.log_path).parent
        if _real_dir(private) is None:
            continue  # a link: what it points at is not this run's
        with suppress(OSError):
            for entry in [e for e in private.iterdir() if e.name != "run"]:
                remove_tree(entry)  # not a file or a link
                with suppress(OSError):
                    entry.unlink()
        remove_tree(private)
        if os.path.lexists(private):
            with suppress(OSError, ValueError):  # a closed stderr does not end the removal
                print(f"ALERT verifier cleanup: {_shown(private)} was not removed", file=sys.stderr)

"""Small helpers of a verify run: the receipt binding with deferred tests (#229), and the removal
of the run's scratch clones."""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import Any

from cairnwork.deferred_tests import OVERLAY_RULE
from cairnwork.gitcmd import run_git
from cairnwork.notary_verify import binding_extras
from cairnwork.run_tags import DISCARD_MARK
from cairnwork.run_tree import remove_tree as remove_tree
from cairnwork.verify_cleanup import (
    _index_names,
    _is_link,
    _run_dirs,
    path_absent,
    write_start_mark,
)
from cairnwork.workspace import WorkspaceError


def binding_of(task, head: str, test_files: tuple[str, ...], judged: str, plan) -> dict[str, Any]:
    """#229: what the receipt is bound to. The scratch commit that carried the tests dies with
    the scratch clone and its id cannot be rebuilt (commit time), so the receipt names the PR head,
    the tests and the tree that ran, which a receiver rebuilds with deferred_tests.overlay_tree."""
    tree = run_git(task.repo, "rev-parse", f"{judged}^{{tree}}").strip()
    return binding_extras(task, plan, test_files) | {
        "rule": OVERLAY_RULE, "base": task.base_commit, "head": head,
        "test_commit": task.test_commit, "test_paths": sorted(test_files), "executed_tree": tree,
        "verifiers": [[verifier_id, list(argv)] for verifier_id, argv in task.verifiers],
    }  # fmt: skip


def drop_marker(marker: Path, run_root: Path, account: Any, *clones: Path) -> None:
    """The run ended: its marker goes once its clones are gone and nothing it removes stayed
    (``_stuck``), under the state's run root and under the run root of the account the run
    started with (not looked up again: what it made is there). One that stayed keeps the marker,
    so every later clean-up names the attempt and tries again."""
    roots = [run_root] + ([account.run_root] if account is not None else [])
    if all(map(path_absent, clones)) and not any(_stuck(r, marker.name) for r in roots):
        unlink_marker(marker)


START_ROOT = "verifier-account-start-root"  # named while what the run removes stays under it


def mark_start(fd: int, marker: Path, account: Any) -> None:
    """#2272: the start mark in the held marker, and the run root of the account the run starts
    with in a sidecar ``<attempt>.root`` (not in the marker: ``read_start_mark`` trusts only the
    boot-mark form). One that cannot be written leaves later clean-ups with the account they
    look up then, as before."""
    write_start_mark(fd)
    if account is None:
        return
    with suppress(OSError):
        side = os.open(_side(marker), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            data = os.fsencode(str(account.run_root))
            if os.write(side, data) != len(data):
                raise OSError("short write")
        except OSError:
            _side(marker).unlink(missing_ok=True)
        finally:
            os.close(side)


def start_root_left(marker: Path) -> list[str]:
    """#2272: ``[START_ROOT]`` while what the run removes stays (``_stuck``) under the run root
    its account had at start, or the sidecar cannot be read; [] with no sidecar. That root is
    only looked at, never removed under: the sidecar is state on disk, not trusted for a path a
    remover acts on (removal stays under the account a clean-up looks up)."""
    side = _side(marker)
    if path_absent(side):
        return []
    try:
        fd = os.open(side, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            root = Path(os.fsdecode(os.read(fd, 4096)))
        finally:
            os.close(fd)
    except (OSError, ValueError):
        return [START_ROOT]
    if not root.is_absolute() or "\x00" in str(root):  # no path a lookup takes
        return [START_ROOT]
    return [START_ROOT] if _stuck(root, marker.name) else []


def unlink_marker(marker: Path) -> None:
    """The marker goes (an OSError is the caller's: it keeps the attempt), then its sidecar."""
    marker.unlink(missing_ok=True)
    with suppress(OSError):
        _side(marker).unlink(missing_ok=True)


def _side(marker: Path) -> Path:
    return marker.with_name(f"{marker.name}.root")


def _stuck(root: Path, attempt_id: str) -> bool:
    """What a run removes itself and could not: a ``.work`` checkout, a clone, an index, and any
    private directory's ``run/`` (also of one meant to go whole: its ``run/`` is what stops it),
    and the mark a discard leaves when it stops part way (``run_tree.discard_private``, #2273).
    A private directory kept without ``run/`` is not: the Core log, the P2P logs ``logs`` names
    and a control run's are kept on purpose (``cleanup`` may still sweep them later). A root that
    cannot be listed, or is not a directory, and a path that cannot be looked at, count as
    something left: only "no such file" is gone (``path_absent``)."""
    if path_absent(root):
        return False
    try:
        works, privates, clones = _run_dirs(root, attempt_id)
        dirs = [p.parent if p.name == "run" else p for p in privates]
        runs = [d if _is_link(d) else d / "run" for d in dirs]
        marks = [d / DISCARD_MARK for d in dirs if not _is_link(d)]  # a discard that stopped
    except OSError:
        return True
    own = [root / n for n in (attempt_id, *_index_names(attempt_id))]
    return not all(map(path_absent, works + runs + marks + clones + own))


def remove_clone(remover, run_root, result) -> None:
    """remover is workspace.remove_attempt_clone, passed in by the caller (tests patch it there)."""
    try:
        remover(run_root, result.attempt_id)
    except WorkspaceError as exc:  # keep the run's own outcome; note the leftover
        result.logs.append(f"cleanup failed: {exc}")

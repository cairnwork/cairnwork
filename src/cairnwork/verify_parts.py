"""Small helpers of a verify run: the receipt binding with deferred tests (#229), and the removal
of the run's scratch clones."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from cairnwork.deferred_tests import OVERLAY_RULE
from cairnwork.gitcmd import run_git
from cairnwork.notary_verify import binding_extras
from cairnwork.run_tree import remove_tree as remove_tree
from cairnwork.verify_cleanup import leftovers, path_absent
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
    """The run ended: its marker goes once its clones and run directories are gone. One that
    stayed (a clone, a ``.work`` checkout, a private directory's ``run/``, also under the verifier
    account's run root) keeps it, so every later clean-up names the attempt and tries again.
    ``account`` is the one the run started with, not looked up again: what it made is there."""
    roots = [run_root] + ([account.run_root] if account is not None else [])
    if all(map(path_absent, clones)) and not any(leftovers(r, marker.name) for r in roots):
        marker.unlink(missing_ok=True)


def remove_clone(remover, run_root, result) -> None:
    """remover is workspace.remove_attempt_clone, passed in by the caller (tests patch it there)."""
    try:
        remover(run_root, result.attempt_id)
    except WorkspaceError as exc:  # keep the run's own outcome; note the leftover
        result.logs.append(f"cleanup failed: {exc}")

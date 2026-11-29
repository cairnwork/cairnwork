"""Two helpers of a verify run: the receipt binding with deferred tests (#229), and the removal
of the run's scratch clone."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

from cairnwork.deferred_tests import OVERLAY_RULE
from cairnwork.gitcmd import run_git
from cairnwork.notary_verify import binding_extras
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


def remove_clone(remover, run_root, result, *, task=None, candidate="") -> None:
    """remover is workspace.remove_attempt_clone, passed in by the caller (tests patch it there)."""
    if os.environ.get("CAIRNWORK_EXPERIMENTAL_VERIFIED_RETENTION") == "1" and task is not None:
        repo, base, test_commit = task.repo, task.base_commit, task.test_commit
        logs = getattr(result, "logs", ())
        payload = {
            "attempt_id": result.attempt_id,
            "status": "VERIFIED" if result.verified else "FAILED",
            "repo": str(repo),
            "base": base,
            "candidate": candidate,
            "test_commit": test_commit,
            "logs": list(logs),
            "state": str(Path(run_root).parent),
        }
        try:
            root = Path(__file__).resolve().parents[2]
            subprocess.run(
                [sys.executable, "-m", "experimental.verified_retention", "record"],
                input=json.dumps(payload),
                text=True,
                cwd=root,
                check=False,
                timeout=60,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass  # optional diagnostic retention must never affect the verdict or cleanup
    try:
        remover(run_root, result.attempt_id)
    except WorkspaceError as exc:  # keep the run's own outcome; note the leftover
        result.logs.append(f"cleanup failed: {exc}")

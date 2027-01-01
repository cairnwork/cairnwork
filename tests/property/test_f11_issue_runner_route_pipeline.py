"""F11: issue runner, pipeline, route and ledger entries refuse what they must not trust.

Every test goes through a public entry (``issue_runner.take`` / ``settle``, ``Intake.submit`` /
``in_flight``, ``pipeline.run_task`` / ``check_task``, ``taskpaths``, ``gitcmd``) and funnels any
failure into one plain ``assert``, so a parent that lacks the behaviour is red by assertion.

CAUGHT (a test fails on the member's parent, passes on main):
  80f683baa7  settle's failure comment does not echo the task's private ``detail``
  d7c19beab2  run_task / run_bound_task refuse a blackbox declaration before the worker
  3f90e01868  check_task rejects protected paths in allowed_files
  bfd13820a0  in_flight reports foreign ledger rows apart from its own count
  0a51d4a794, ef8092fc64  take refuses a foreign / odd origin or a multi-branch mirror
  13366f449c  Intake.submit refuses a multi-branch mirror
  4a9adf7184  check_task_paths: git that cannot run is an error, not "no paths"
  a2d5d88f67  run_git errors carry git's stderr tail without credentials; bad timeout refused

Also CAUGHT, in this file: 007e7fced0 (Intake.submit refuses a base outside origin/main; the config
key is passed only where the parent knows it). The other F11 commits are in test_f11_more.py;
03b27ad0b6 (new Evidence.denial_of API) is UNPORTABLE: its parent has no behaviour to be red.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from f11_common import (
    _GIT_ENV,
    _QUICK,
    _git,
    _need,
    _outcome,
    _repo,
    _spec,
    _submit_fixture,
)
from hypothesis import given
from hypothesis import strategies as st

# -- Intake.submit: mirror and base ---------------------------------------------------------


@pytest.mark.parametrize("category", ["wildcard", "no refspec", "extra local", "extra origin",
                                      "other remote", "second remote"])  # fmt: skip
def test_submit_refuses_a_multi_branch_mirror(category: str) -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-sub-") as temp, \
            patch.object(intake_mod, "_spawn", lambda *_a, **_k: None), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        intake, mirror, payload, _repo_path = _submit_fixture(Path(temp))
        head = _git(mirror, "rev-parse", "HEAD")
        if category == "wildcard":
            _git(
                mirror,
                "config",
                "remote.origin.fetch",
                "+refs/heads/*:refs/remotes/origin/*",
            )
        elif category == "no refspec":
            _git(mirror, "config", "--unset-all", "remote.origin.fetch")
        elif category == "extra local":
            _git(mirror, "update-ref", "refs/heads/hidden", head)
        elif category == "extra origin":
            _git(mirror, "update-ref", "refs/remotes/origin/hidden", head)
        elif category == "other remote":
            _git(mirror, "update-ref", "refs/remotes/upstream/hidden", head)
        else:
            _git(mirror, "remote", "add", "upstream", str(mirror))
            _git(
                mirror,
                "config",
                "remote.upstream.fetch",
                "+refs/heads/*:refs/remotes/upstream/*",
            )
            _git(mirror, "update-ref", "refs/remotes/upstream/main", head)
        kind, msg = _outcome(lambda: intake.submit(payload))
        count = intake.in_flight()["count"]
    assert kind == "RuntimeError" and "LINEAGE_MIRROR_NOT_SINGLE_BRANCH" in msg, (
        kind,
        msg,
    )
    assert count == 0


def test_submit_refuses_a_base_that_is_not_in_origin_main() -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-base-") as temp, \
            patch.object(intake_mod, "_spawn", lambda *_a, **_k: None), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        root = Path(temp)
        known = getattr(intake_mod, "DEFAULT_CONFIG", {})
        cfg = {"require_base_on_main": True} if "require_base_on_main" in known else {}
        intake, mirror, payload, repo = _submit_fixture(root, **cfg)
        _git(repo, "checkout", "-q", "-b", "hidden")
        (repo / "src" / "a.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "hidden")
        payload["base_commit"] = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "main")
        _git(mirror, "remote", "set-url", "origin", str(repo))
        kind, msg = _outcome(lambda: intake.submit(payload))
        count = intake.in_flight()["count"]
    assert kind != "ok", "a commit outside origin/main was bound"
    assert "BASE_NOT_ON_MAIN" in msg or "ORIGIN_FETCH_FAILED" in msg, (kind, msg)
    assert count == 0


@pytest.mark.parametrize("test_commit", ["", "a" * 40])
def test_run_task_and_run_bound_task_refuse_a_blackbox_before_the_worker(
    test_commit: str,
) -> None:
    pipeline = _need("cairnwork.pipeline")
    bb = _need("cairnwork.blackbox")
    ownership = _need("cairnwork.ownership")
    from cairnwork.journal import Journal
    from cairnwork.notary import Notary
    from cairnwork.workers import WorkerDefaults

    calls: list[int] = []

    class Counting(WorkerDefaults):
        def run(self, workdir: Path, task: Any) -> None:
            calls.append(1)

    decl = bb.Declaration(
        "f" * 64,
        (bb.Check("add", "calc", "add", (bb.Case("c1", "[2,3]", "{}", "5"),)),),
    )
    with tempfile.TemporaryDirectory(prefix="f11-bb-") as temp:
        root = Path(temp)
        spec = _spec(_repo(root), test_commit=test_commit, blackbox=decl)
        stores = {
            "ledger": ownership.OwnershipLedger(root / "own.sqlite"),
            "notary": Notary(root / "notary.sqlite"),
            "journal": Journal(root / "j.sqlite"),
            "worker": Counting(),
            "run_root": root / "runs",
        }
        first = _outcome(lambda: pipeline.run_task(spec, **stores))
        bound = stores["ledger"].bind(spec.idempotency_key, spec.request(), ownership.OWNER,
                                      spec.card_hash)  # fmt: skip
        second = _outcome(lambda: pipeline.run_bound_task(spec, bound.record.task_id, **stores))
        status = stores["ledger"].get(task_id=bound.record.task_id).status
    assert first[0] == "TaskRejected" and "BAD_BLACKBOX" in first[1], first
    assert second[0] == "TaskRejected" and "BAD_BLACKBOX" in second[1], second
    assert calls == [] and status == "BOUND"


@_QUICK
@given(name=st.sampled_from([".github/workflows/x.yml", "uv.lock", ".github/CODEOWNERS"]))
def test_check_task_rejects_every_protected_path(*, name: str) -> None:
    task = _need("cairnwork.issue_task")
    pipeline = _need("cairnwork.pipeline")
    with tempfile.TemporaryDirectory(prefix="f11-prot-") as temp:
        spec = _spec(_repo(Path(temp)), allowed_files=(name,))
        kind, msg = _outcome(lambda: pipeline.check_task(spec))
    assert task.is_protected(name)
    assert kind == "TaskRejected", (kind, msg)


# -- taskpaths and gitcmd -------------------------------------------------------------------


def test_check_task_paths_treats_git_that_cannot_run_as_an_error() -> None:
    paths = _need("cairnwork.taskpaths")
    with tempfile.TemporaryDirectory(prefix="f11-tp-") as temp:
        repo = _repo(Path(temp))
        base = _git(repo, "rev-parse", "HEAD")
        gone = Path(temp) / "not-a-directory"  # git cannot start there: it did not run at all
        started = _outcome(lambda: paths.check_task_paths(repo, base, ("src/a.py",), ()))
        missing = _outcome(lambda: paths.check_task_paths(gone, base, ("src/a.py",), ()))
    assert started == ("ok", "")
    assert missing[0] == "RuntimeError", missing


def test_run_git_error_keeps_git_stderr_but_not_the_credential() -> None:
    gitcmd = _need("cairnwork.gitcmd")
    secret = "SECRETPASSWORD"
    with tempfile.TemporaryDirectory(prefix="f11-rg-") as temp:
        repo = _repo(Path(temp))
        kind, msg = _outcome(lambda: gitcmd.run_git(repo, "show-ref", "--verify",
                                                    f"x://u:{secret}@h/p"))  # fmt: skip
    assert kind != "ok"
    assert secret not in msg
    assert "not a valid ref" in msg, msg


@_QUICK
@given(timeout=st.sampled_from([0, -1, -0.5]))
def test_run_git_refuses_a_non_positive_timeout(*, timeout: float) -> None:
    gitcmd = _need("cairnwork.gitcmd")
    with tempfile.TemporaryDirectory(prefix="f11-to-") as temp:
        repo = _repo(Path(temp))
        kind, msg = _outcome(lambda: gitcmd.run_git(repo, "status", timeout=timeout))
    assert kind == "ValueError", (kind, msg)

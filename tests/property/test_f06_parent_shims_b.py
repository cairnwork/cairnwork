"""F06 properties, second file: publication binding (07fb9dda2b, #61/#168) and group kill
(a6631b70f1, #731/#736).

Family rule: what is published or left running is exactly what was verified. The issue runner
refuses to push a candidate that is not the notarized one (RECEIPT_BINDING_MISMATCH, nothing pushed,
the Issue unchanged); post_verified._run leaves no member of the child's process group behind after
a normal exit. Parent-absent helpers (tests/issue_helpers.py, Notary.bound_to) are replaced here by
inline copies of the test-side helpers and by the black-box outcome (no PR, no pushed branch).
"""

# ruff: noqa: F811

from __future__ import annotations

import itertools
import os
import signal
import subprocess
import time
from typing import Any

import cairnwork.issue_runner as runner
from cairnwork.core_request import AcceptanceSpec, VerifierObservation
from cairnwork.intake import Intake
from conftest import commit_change, git
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from test_issue_runner import FakeGitHub, _git_without_credentials, issue, setup  # noqa: F401

_NUMBERS = itertools.count(100)
ATTEMPT = "a" + "1" * 16
NO_FIXTURE_CHECK = [HealthCheck.function_scoped_fixture]


def _notarize(setup: Any, taken: dict[str, Any], commit: str) -> None:
    request = setup["intake"].load_request(taken["task_id"])
    diff = git(
        setup["clone"],
        "diff",
        "--name-only",
        "--no-renames",
        request.base_commit,
        commit,
    )
    spec = AcceptanceSpec(
        taken["task_id"], "sha256:" + "c" * 64, ("pytest",), tuple(diff.split())
    )
    obs = (VerifierObservation("pytest", "artifact-1", "sha256:" + "e" * 64, True),)
    setup["intake"].notary.notarize(
        taken["task_id"],
        ATTEMPT,
        spec,
        setup["clone"],
        request.base_commit,
        commit,
        obs,
    )


def _completed(taken: dict[str, Any], commit: str):
    return lambda self, **kw: {
        "task_id": taken["task_id"],
        "status": "COMPLETED",
        "core_verified": True,
        "attempt_id": ATTEMPT,
        "candidate_commit": commit,
        "detail": "",
    }


@settings(max_examples=25, deadline=None, suppress_health_check=NO_FIXTURE_CHECK)
@given(pair=st.lists(st.integers(0, 10**6), min_size=2, max_size=2, unique=True))
def test_a_candidate_that_is_not_the_notarized_one_is_not_pushed(
    setup, monkeypatch, pair: list[int]
) -> None:
    number = next(_NUMBERS)
    github = FakeGitHub([issue(number)])
    clone = setup["clone"]
    taken = runner.take(setup["intake"], github, clone)[0]
    git(clone, "checkout", "-q", "--detach")  # candidates stay off the mirror's main
    try:
        notarized = commit_change(clone, {"src/calc.py": f"x = {pair[0] + 10}\n"})
        _notarize(setup, taken, notarized)
        other = commit_change(clone, {"src/calc.py": f"x = {pair[1] + 10}\n"})
        monkeypatch.setattr(Intake, "status", _completed(taken, other))
        monkeypatch.setattr(runner, "_git", _git_without_credentials)
        out = runner.settle(setup["intake"], github, clone)
    finally:
        git(clone, "checkout", "-q", "main")
    assert github.prs == [], out
    assert github.labels[number] == {runner.RUNNING}
    assert git(setup["origin"], "for-each-ref", "refs/heads/cairnwork") == ""


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@settings(max_examples=25, deadline=None)
@given(extra=st.integers(min_value=1, max_value=3))
def test_a_normal_exit_leaves_no_group_member_running(extra: int) -> None:
    from cairnwork import post_verified

    script = "".join("sleep 60 >/dev/null 2>&1 & echo $!; " for _ in range(extra))
    code, out, _ = post_verified._run(["/bin/sh", "-c", script], 20, dict(os.environ))
    pids = [int(token) for token in out.split()]
    try:
        assert code == 0 and len(pids) == extra
        deadline = time.monotonic() + 5
        while any(_alive(p) for p in pids) and time.monotonic() < deadline:
            time.sleep(0.05)
        assert not [p for p in pids if _alive(p)], (
            "a group member outlived the hook run"
        )
    finally:
        for pid in pids:
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            else:
                subprocess.run(["/bin/sh", "-c", f"wait {pid}"], check=False)

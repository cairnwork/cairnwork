"""F11: issue runner, pipeline, route and ledger entries refuse what they must not trust.

Every test goes through a public entry (``issue_runner.take`` / ``settle``, ``Intake.submit`` /
``in_flight``, ``pipeline.run_task`` / ``check_task``, ``taskpaths``, ``gitcmd``) and funnels any
failure into one plain ``assert``, so a parent that lacks the behaviour is red by assertion.

CAUGHT (a test fails on the member's parent, passes on main):
  80f683baa7  settle's failure comment does not echo the task's private ``detail``
  d7c19beab2  run_task / run_bound_task refuse a blackbox declaration before the worker
  3f90e01868  check_task rejects protected paths in allowed_files
  bfd13820a0  in_flight reports foreign ledger rows apart from its own count
  0a51d4a794, ef8092fc64, f2398b6e71  take refuses a foreign / odd origin or a multi-branch mirror
  13366f449c  Intake.submit refuses a multi-branch mirror
  4a9adf7184  check_task_paths: git that cannot run is an error, not "no paths"
  a2d5d88f67  run_git errors carry git's stderr tail without credentials; bad timeout refused

Guarded on main only (parent is red by BAD_CONFIG, not its own change): 007e7fced0.

INEXPRESSIBLE through a parent public entry: 03b27ad0b6 (new Evidence.denial_of API),
fc234443da (new attempt_gate module), d93d50c269 and 11f480d03a (verifier-internal run tags),
9560e7a084 and caa74e8292 (need a spawned runner with an installed console script).
"""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace

from f11_common import (
    _HEAD,
    _QUICK,
    _git,
    _GitHub,
    _Intake,
    _need,
    _outcome,
    _quiet_hook,
    _repo,
    _take_outcome,
)
from hypothesis import given
from hypothesis import strategies as st

# -- settle: the failure comment ------------------------------------------------------------


@_QUICK
@given(detail=st.text(alphabet="abcdefXYZ0123456789 -_:", min_size=6, max_size=60))
def test_settle_failure_comment_does_not_echo_the_task_detail(*, detail: str) -> None:
    runner = _need("cairnwork.issue_runner")
    secret = f"private-detail:{detail}"
    github = _GitHub()
    github.issues = lambda label: [{"number": 7}] if label != "cairnwork" else []  # type: ignore[method-assign]
    with tempfile.TemporaryDirectory(prefix="f11-settle-") as temp:
        state = Path(temp)
        key = f"gh:Example/repo#7:{'a' * 16}"
        bound = SimpleNamespace(task_id="t" * 8, idempotency_key=key, card_hash=key + "x",
                                status="FAILED")  # fmt: skip
        ledger = SimpleNamespace(get=lambda **_kw: bound)
        status = {
            "status": "FAILED",
            "task_id": "t" * 8,
            "detail": secret,
            "core_verified": False,
        }
        intake = _Intake(state, ledger, status)
        runner._remember(intake, "Example/repo", 7, "t" * 8, "a" * 64)
        with _quiet_hook():
            out = _outcome(lambda: runner.settle(intake, github, state))
    posted = "\n".join(text for _n, text in github.comments)
    assert out == ("ok", ""), out
    assert github.comments, "the failure was not reported on the Issue"
    assert secret not in posted
    assert detail not in posted


@_QUICK
@given(number=st.integers(min_value=1, max_value=10**6), corrupt=st.booleans())
def test_settle_without_a_readable_owned_row_changes_nothing(*, number: int, corrupt: bool) -> None:
    runner = _need("cairnwork.issue_runner")
    ownership = _need("cairnwork.ownership")
    with tempfile.TemporaryDirectory(prefix="f11-ledger-") as temp:
        state = Path(temp)
        path = state / "ownership.sqlite"
        ledger = ownership.OwnershipLedger(path)
        if corrupt:
            path.write_bytes(b"not a sqlite ledger")
        intake = _Intake(state, ledger)
        github = _GitHub(number)
        github.issues = lambda label: [{"number": number}] if label != "cairnwork" else []  # type: ignore[method-assign]
        runner._remember(intake, "Example/repo", number, "task", "a" * 64)
        with _quiet_hook():
            result = runner.settle(intake, github, state)
    assert len(result) == 1 and "error" in result[0] and "pr" not in result[0]
    assert github.labels == [] and github.comments == []


# -- take: lineage of the clone -------------------------------------------------------------


@_QUICK
@given(
    owner=st.sampled_from(["Other", "evil", "Example2"]),
    name=st.sampled_from(["repo", "x"]),
)
def test_take_refuses_a_clone_whose_origin_is_another_repository(*, owner: str, name: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-lin-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", f"https://github.com/{owner}/{name}.git")
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_REPOSITORY_MISMATCH" in msg, (kind, msg)


@_QUICK
@given(url=st.sampled_from(["http://github.com/Example/repo.git",
                            "https://user:tok@github.com/Example/repo.git",
                            "git@github.com:Example/repo.git", "/tmp/nowhere"]))  # fmt: skip
def test_take_refuses_an_origin_that_is_not_a_plain_https_url(*, url: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-url-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", url)
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_REMOTE_UNKNOWN" in msg, (kind, msg)


@_QUICK
@given(
    refspec=st.sampled_from(
        [
            "+refs/heads/*:refs/remotes/origin/*",
            "",
            "+refs/heads/dev:refs/remotes/origin/dev",
        ]
    )
)
def test_take_refuses_a_clone_that_is_not_single_branch(*, refspec: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-sb-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", _HEAD)
        _git(clone, "config", "--unset-all", "remote.origin.fetch")
        if refspec:
            _git(clone, "config", "remote.origin.fetch", refspec)
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_MIRROR_NOT_SINGLE_BRANCH" in msg, (
        kind,
        msg,
    )


def test_take_ignores_an_origin_url_spoofed_through_the_environment() -> None:
    with tempfile.TemporaryDirectory(prefix="f11-spoof-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", "https://github.com/Other/repo.git")
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        spoof = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.origin.url",
                 "GIT_CONFIG_VALUE_0": _HEAD}  # fmt: skip
        kind, msg = _take_outcome(clone, env=spoof)
    assert kind == "RuntimeError" and "LINEAGE_REPOSITORY_MISMATCH" in msg, (kind, msg)


# -- ledger: foreign rows ------------------------------------------------------------------


@_QUICK
@given(key=st.text(alphabet="abcdefgh", min_size=1, max_size=8))
def test_in_flight_reports_foreign_rows_apart_from_its_own_count(*, key: str) -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-inf-") as temp:
        state = Path(temp) / "state"
        state.mkdir()
        intake = intake_mod.Intake(state)
        before = intake.in_flight()
        bound = intake.ledger.bind(key, {"a": 1}, "nexus-new", "c" * 8)
        after = intake.in_flight()
    task_id = bound.record.task_id
    assert before.get("foreign_task_ids") == []
    assert task_id in (after.get("foreign_task_ids") or [])
    assert task_id not in after["task_ids"] and after["count"] == 0

"""F11: issue runner, pipeline, route and ledger fields.

Common rule: fields written to PRs, comments or the ledger must come from validated values;
settle must not report success when the ledger is unreadable or a row is missing.

Sources: 80f683baa7 (PR #131 / Issue #58, validated PR and comment fields),
4a9adf7184 (PR #1174 / Issue #483, malformed stored requests),
bfd13820a0 (PR #153 / Issue #143, foreign ledger rows),
13366f449c (PR #1262 / Issue #1244, route lineage refusal), and
fc234443da (PR #167 / Issue #57, trust re-check before dispatch).

Directly exercised member: 80f683baa7. The settle ledger-failure and unreadable stored-request
properties test the common rule through current entrances, but do not claim to cover a specific
member commit. The remaining members touch separate pipeline, verifier, run-tag, lineage,
mirror, path-validation, origin and CLI-routing entry points; this file does not claim coverage
for them because a single shared invariant does not provide a sound oracle for those contracts.
The uncovered members are 03b27ad0b6, 13366f449c, d93d50c269, 11f480d03a, 4a9adf7184,
d7c19beab2, fc234443da, 007e7fced0, a2d5d88f67, bfd13820a0, 9560e7a084, f2398b6e71,
ef8092fc64, 3f90e01868, 0a51d4a794 and caa74e8292.
"""

from __future__ import annotations

import importlib
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_TARGET_MODULES = {
    "cairnwork.issue_publish",
    "cairnwork.issue_runner",
    "cairnwork.issue_hook",
    "cairnwork.ownership",
    "cairnwork.issue_task",
}


def _need(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name in _TARGET_MODULES and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"parent lacks target module {exc.name}")
        raise


class _GitHub:
    def __init__(self, number: int) -> None:
        self.repo = "Example/repo"
        self.number = number
        self.labels: list[tuple[int, str, str]] = []
        self.comments: list[tuple[int, str]] = []
        self.prs: list[Any] = []

    def issues(self, _label: str) -> list[dict[str, Any]]:
        return [{"number": self.number}]

    def relabel(self, number: int, add: str, remove: str) -> None:
        self.labels.append((number, add, remove))

    def comment(self, number: int, text: str) -> None:
        self.comments.append((number, text))


class _Intake:
    def __init__(self, state: Path, ledger: Any) -> None:
        self.state = state
        self.ledger = ledger


class _CodedRuntimeError(RuntimeError):
    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


@settings(max_examples=25, deadline=None)
@given(
    status=st.text(max_size=80),
    phase=st.text(max_size=80),
    detail=st.text(max_size=120),
)
def test_failure_comment_never_echoes_unvalidated_status_phase_or_detail(
    *, status: str, phase: str, detail: str
) -> None:
    publish = _need("cairnwork.issue_publish")
    untrusted_status = f"untrusted-status:{status}"
    untrusted_phase = f"untrusted-phase:{phase}"
    secret = f"private-detail:{detail}"

    text = publish.failure_text(
        {"status": untrusted_status, "phase": untrusted_phase, "detail": secret}
    )

    assert "`UNKNOWN`" in text
    assert untrusted_status not in text
    assert untrusted_phase not in text
    assert secret not in text
    assert "細節在 Cairnwork 本機輸出" in text


@settings(max_examples=25, deadline=None)
@given(
    owner=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=20),
    name=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=20),
    number=st.integers(min_value=1, max_value=10**9),
    suffix=st.sampled_from(["?x=1", "#comment", "/extra", "\n@attacker"]),
)
def test_done_comment_only_includes_an_exact_configured_repository_pr_url(
    *, owner: str, name: str, number: int, suffix: str
) -> None:
    publish = _need("cairnwork.issue_publish")
    repo = f"{owner}/{name}"
    valid = f"https://github.com/{repo}/pull/{number}"
    accepted = publish.done_text(valid, repo)
    rejected = publish.done_text(valid + suffix, repo)

    assert valid in accepted
    assert "draft PR 已開，連結在 Cairnwork 本機輸出" in rejected
    assert valid + suffix not in rejected


@settings(max_examples=25, deadline=None)
@given(
    chars=st.text(alphabet="!@#$%^&*()-=+[]{};:'`,. /\\\n\t", min_size=1, max_size=90),
)
def test_refusal_comment_code_is_only_an_uppercase_machine_code(*, chars: str) -> None:
    publish = _need("cairnwork.issue_publish")
    exc = _CodedRuntimeError("secret " + chars, code="bad-code:" + chars)

    assert publish.refusal_code(exc) == "REFUSED"
    assert "private:" + chars not in publish.refusal_text(exc, "needs-fix", "queue")


@settings(max_examples=25, deadline=None)
@given(status=st.sampled_from(["BOUND", "DISPATCHED", "COMPLETED", "FAILED", "CANCELLED"]))
def test_unreadable_request_on_a_live_row_is_not_relabelled_as_needs_fix(*, status: str) -> None:
    task = _need("cairnwork.issue_task")
    bound = SimpleNamespace(card_hash="card", status=status, task_id="task")

    def unreadable(_task_id: str) -> Any:
        raise task.RequestUnreadable("request missing")

    if status == "FAILED":
        with pytest.raises(task.IssueRefused) as caught:
            task.adoptable(bound, unreadable, {"card_hash": "card"})
        assert caught.value.code == "TASK_BOUND_REQUEST_UNREADABLE"
    else:
        with pytest.raises(task.RequestUnreadable):
            task.adoptable(bound, unreadable, {"card_hash": "card"})


@settings(max_examples=25, deadline=None)
@given(
    number=st.integers(min_value=1, max_value=10**9),
    task_id=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=24),
    corrupt=st.booleans(),
)
def test_settle_does_not_change_issue_state_without_a_readable_owned_row(
    *, number: int, task_id: str, corrupt: bool
) -> None:
    runner = _need("cairnwork.issue_runner")
    hook = _need("cairnwork.issue_hook")
    ownership = _need("cairnwork.ownership")
    with tempfile.TemporaryDirectory(prefix="f11-ledger-") as temp:
        state = Path(temp)
        ledger_path = state / "ownership.sqlite"
        ledger = ownership.OwnershipLedger(ledger_path)
        if corrupt:
            ledger_path.write_bytes(b"not a sqlite ledger")
        intake = _Intake(state, ledger)
        runner._remember(intake, "Example/repo", number, task_id, "a" * 64)
        github = _GitHub(number)

        with patch.object(hook, "run_owed", lambda *_args, **_kwargs: None):
            result = runner.settle(intake, github, state)

    assert len(result) == 1
    assert "error" in result[0]
    assert "pr" not in result[0]
    assert github.labels == []
    assert github.comments == []
    assert github.prs == []

"""#1806 (#1804) as a property: a collected-tests check reports the reason of its own run, whatever
another check does in the meantime, even one under the same run id; and an Issue refusal's detail
never carries a hidden character. The verifier runs are stand-ins: the second check runs inside the
first one's base probe, so no thread or timing is involved."""

from __future__ import annotations

import unicodedata
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_collected, deferred_tests
from cairnwork.issue_task import IssueRefused

WHY = st.sampled_from(["collect-timeout", "collect-forged", "collect-over-cap", "collect-mutated"])
FILES = ("tests/test_a.py",)


def _task(name: str, why: str | None) -> Any:
    """A task whose test commit run gives ``why`` as its reason (None: it reads fine)."""
    return SimpleNamespace(test_commit=f"test-{name}", base_commit=f"base-{name}", why=why)


def _run_check(task: Any) -> str:
    """The refusal text of one check, "" when it refuses nothing."""
    try:
        deferred_collected.check(None, task, FILES, (), "run")
    except deferred_tests.TestCommitRejected as exc:
        return str(exc)
    return ""


@given(WHY, st.none() | WHY)
@example("collect-timeout", None)  # the bug: the other check's cleanup dropped this one's reason
@example("collect-timeout", "collect-forged")
def test_a_check_reports_its_own_reason_whatever_another_check_does(mine, theirs):
    tasks = {"test-outer": _task("outer", mine), "test-inner": _task("inner", theirs)}
    inner: list[str] = []

    def run_verifiers(ctx, commit, specs, run_id):
        if commit == "base-outer" and not inner:  # outer's reason is noted, not yet reported
            inner.append(_run_check(tasks["test-inner"]))
        return [SimpleNamespace(commit=commit, log_path="/nonexistent/run/log")]

    def read_collected(run):
        why = tasks[run.commit].why if run.commit in tasks else None
        return deferred_collected.Collected(unusable=why or "")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(deferred_collected, "run_verifiers", run_verifiers)
        patch.setattr(deferred_collected, "read_collected", read_collected)
        patch.setattr(deferred_collected, "discard_runs", lambda runs: None, raising=False)
        patch.setattr(deferred_collected, "_exists", lambda task, path: True)
        outer = _run_check(tasks["test-outer"])

    assert f"({mine}:" in outer, f"mine={mine} theirs={theirs}: {outer}"
    assert len(inner) == 1
    if theirs is None:
        assert inner == [""]
    else:
        assert f"({theirs}:" in inner[0], f"mine={mine} theirs={theirs}: {inner[0]}"


def _hidden(char: str) -> bool:
    category = unicodedata.category(char)
    return category[0] == "C" or category in ("Zl", "Zp", "Mn", "Me")


HIDDEN = st.sampled_from(
    ["\n", "\r", "\x00", "\x1b", "\x7f", "\u202e", "\u2028", "\u034f", "\ufe0f"]
)


@given(st.text(max_size=20), HIDDEN, st.text(alphabet="abcxyz019", min_size=1, max_size=8))
@example("block", "\n", "abc")
def test_an_issue_refusal_detail_never_carries_a_hidden_character(head, hidden, tail):
    text = str(IssueRefused("TASK_BLOCK_INVALID", head + hidden + tail))
    assert text.startswith("TASK_BLOCK_INVALID: ") and text.endswith(tail), repr(text)
    assert not [c for c in text if _hidden(c)], repr(text)

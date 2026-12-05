"""#2049: an unreadable git diff refuses (it used to let the verdict stand)."""

import subprocess
import types

import pytest

from cairnwork import runtime_source as rs
from cairnwork.gitcmd import GitCommandError


@pytest.mark.parametrize(
    "error",
    [
        GitCommandError("git diff timed out"),
        GitCommandError("git config failed"),
        subprocess.TimeoutExpired("git", 1),
        OSError("git missing"),
    ],
)
def test_unreadable_git_diff_refuses(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def boom(task, judged_):
        raise error

    monkeypatch.setattr(rs, "_changed", boom)
    result = types.SimpleNamespace(failure_evidence=[])
    out = rs.refusal("", [], None, "x", [], result)
    assert out.startswith("RUNTIME_RECORD_UNAVAILABLE")

"""Refusal and log text made from candidate-controlled strings is escaped or masked.

Sources: 44689703 (#1313), dcfd7483 (#1516), 81d9f528 (#1217), 314519ff (#1257),
1564f5d5 (#1300), 6194f1cb (#227).
"""

from __future__ import annotations

import contextlib
import io
import json
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from conftest import commit_change, git
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

from cairnwork import verify_cli, workspace
from cairnwork.gitcmd import GitCommandError

_HIDDEN = ["\u200b", "\u202e", "\x1b", "\x07"]
_WORD = st.from_regex(r"\A[a-z]{1,8}\Z")
_SECRET = st.from_regex(r"\AZq[0-9]{8}\Z")


@pytest.mark.parametrize(
    "name", ["token", "password", "GITHUB\ufe4dTOKEN", "DB\ufe33PASSWORD"], ids=ascii
)
@pytest.mark.parametrize("equals", ["\u207c", "\u208c", "\ufe66", "\uff1d"], ids=ascii)
@settings(max_examples=2, deadline=None)
@given(secret=_SECRET)
def test_a_secret_behind_a_look_alike_key_is_masked(name: str, equals: str, secret: str) -> None:
    from cairnwork.p2p_probe_log import mask_secrets  # absent in older source trees

    masked = mask_secrets(f"{name}{equals}{secret}\n")
    assert secret not in masked, masked


@pytest.mark.parametrize("hidden", _HIDDEN, ids=ascii)
@settings(max_examples=5, deadline=None)
@given(word=_WORD)
def test_task_and_test_commit_refusals_escape_hidden_characters(hidden: str, word: str) -> None:
    from cairnwork import deferred_overlay, refusal_types  # absent in older source trees

    for error in (
        refusal_types.TaskRejected("CODE", word + hidden),
        deferred_overlay.TestCommitRejected("CODE", word + hidden),
    ):
        assert hidden not in str(error) and word in str(error), ascii(str(error))


@pytest.mark.parametrize("hidden", _HIDDEN, ids=ascii)
@settings(max_examples=3, deadline=None)
@given(word=_WORD)
def test_an_unreadable_candidate_refusal_escapes_the_repo_path(hidden: str, word: str) -> None:
    from cairnwork import verify_candidate  # absent in older source trees

    repo = Path(f"/nonexistent-{word}{hidden}")
    with pytest.raises(workspace.WorkspaceError) as raised:
        verify_candidate._check_parent(repo, "a" * 40, "b" * 40)
    assert hidden not in str(raised.value), ascii(str(raised.value))


@pytest.mark.parametrize("hidden", _HIDDEN, ids=ascii)
@settings(max_examples=3, deadline=None)
@given(word=_WORD)
def test_a_git_failure_is_escaped_in_the_refusal(hidden: str, word: str) -> None:
    def fail(*args: object, **kwargs: object) -> str:
        raise GitCommandError(f"git says {word}{hidden}")

    with patch.object(workspace, "run_git", fail):
        with pytest.raises(workspace.CandidateRejected) as raised:
            workspace._parents(Path("."), "a" * 40)
    said = str(raised.value)
    assert hidden not in said and word in said, ascii(said)


def _refusal(files: dict[str, str], allowed: str) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="prop7-") as made:
        top = Path(made).resolve()
        repo, state = top / "repo", top / "state"
        repo.mkdir()
        state.mkdir(mode=0o700)
        (state / "config.json").write_text(json.dumps({"verifier_account": False}))
        (state / "ACCEPTING").touch()
        git(repo, "init", "-q", "-b", "main")
        git(repo, "config", "user.name", "p")
        git(repo, "config", "user.email", "p@example.invalid")
        base = commit_change(repo, {"tests/test_ok.py": "def test_ok():\n    pass\n"})
        cand = commit_change(repo, files)
        args = ["--state", str(state), "run", "--repo-path", str(repo), "--base", base]
        args += ["--candidate", cand, "--allowed-file", allowed]
        args += ["--verifier", "python3 -m pytest -q tests/test_ok.py"]
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            verify_cli.main(args)
    return json.loads(out.getvalue().strip().splitlines()[-1])


# no shrinking: each example is a whole verify run
@pytest.mark.parametrize("hidden", _HIDDEN, ids=ascii)
@settings(max_examples=1, deadline=None, phases=[Phase.generate])
@given(word=_WORD)
def test_an_out_of_scope_path_is_escaped_in_the_refusal(hidden: str, word: str) -> None:
    out = _refusal({f"src/{word}{hidden}.py": "x = 1\n"}, "src/allowed.py")
    said = json.dumps(out, ensure_ascii=False)
    assert "OUT_OF_SCOPE" in said and hidden not in f"{out.get('reason')}{out.get('detail')}", out


@settings(max_examples=4, deadline=None, phases=[Phase.generate])
@given(_WORD, st.integers(1, 5))
def test_a_whitespace_refusal_names_the_file_and_line(stem: str, line: int) -> None:
    text = "x = 1\n" * (line - 1) + "y = 2 \n"
    out = _refusal({f"src/{stem}.py": text}, f"src/{stem}.py")
    said = f"{out.get('reason')} {out.get('detail')}"
    assert "DIFF_CHECK_FAILED" in said and f"{stem}.py:{line}" in said, out

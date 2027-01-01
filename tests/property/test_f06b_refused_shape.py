"""F06 (batch b): fixed-bug property tests for refusal records."""

from __future__ import annotations

import contextlib
import io
import json
import string
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import route, verify_cli
from cairnwork.pipeline import TaskRejected

_CODE = st.text(alphabet=string.ascii_uppercase + "_", min_size=3, max_size=24)
_WHY = st.text(alphabet=string.ascii_lowercase + " ", min_size=1, max_size=20)


def _args(cli: Any, state: Path) -> list[str]:
    if cli is verify_cli:
        return [
            "--state", str(state), "run", "--repo-path", str(state),
            "--base", "a" * 40, "--candidate", "b" * 40,
            "--allowed-file", "src/x.py", "--verifier", "true",
        ]  # fmt: skip
    return ["--state", str(state), "check"]


@pytest.mark.parametrize("cli", [verify_cli, route])
@settings(max_examples=25, deadline=None)
@given(code=_CODE, why=_WHY)
def test_task_policy_refusal_is_a_uniform_refused_record(cli: Any, code: str, why: str) -> None:
    """d9cbcce9ed (#1152): a task policy refusal prints status REFUSED, verified False, reason."""

    def reject(*_args: object) -> None:
        raise TaskRejected(code, why)

    out = io.StringIO()
    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(cli, "_run" if cli is verify_cli else "_dispatch", reject),
        mock.patch("sys.stdin", io.StringIO("{}")),
        contextlib.redirect_stdout(out),
    ):
        assert cli.main(_args(cli, Path(tmp))) == 2
    result = json.loads(out.getvalue())
    assert result.get("status") == "REFUSED", result
    assert result.get("verified") is False, result
    assert result.get("reason") == code, result
    assert result.get("error") == code, result

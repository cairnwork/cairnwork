"""A run whose credential masks did not hold is never counted (22914153, #353).

The whole verify path runs for real (cairnwork.verify_cli, in process) with the real bwrap policy
builder over a fake home. Only the kernel confinement is left out: the candidate's test process
plays the host event, so no bwrap is needed.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from conftest import commit_change, git
from hypothesis import given, settings
from hypothesis import strategies as st

import cairnwork_sandbox
from cairnwork import verify_cli
from cairnwork_sandbox import bwrap


class _Unconfined(bwrap.BwrapBackend):
    def available(self) -> bool:
        return True

    def wrap(self, argv: list[str], policy_path: Path) -> list[str]:
        return argv


def _verify(top: Path, event: str) -> dict[str, Any]:
    repo, state, home = top / "repo", top / "state", top / "home"
    for path in (repo, home):
        path.mkdir()
    (home / ".netrc").write_text("old\n")
    state.mkdir(mode=0o700)
    (state / "config.json").write_text(json.dumps({"verifier_account": False}))
    (state / "ACCEPTING").touch()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "p")
    git(repo, "config", "user.email", "p@example.invalid")
    test = "from calc import add\ndef test_add():\n    assert add(2, 3) == 5\n"
    base = commit_change(repo, {"calc.py": "add = None\n", "tests/test_calc.py": test})
    body = f"import os\n{event.format(home=str(home))}\ndef add(a, b):\n    return a + b\n"
    cand = commit_change(repo, {"calc.py": body})
    args = ["--state", str(state), "run", "--repo-path", str(repo), "--base", base]
    args += ["--candidate", cand, "--allowed-file", "calc.py"]
    args += ["--verifier", "python3 -m pytest -q tests/test_calc.py"]
    out = io.StringIO()
    with (
        patch.dict(os.environ, {"HOME": str(home)}),
        patch.object(cairnwork_sandbox, "select", lambda: _Unconfined()),
        contextlib.redirect_stdout(out),
    ):
        verify_cli.main(args)
    return json.loads(out.getvalue().strip().splitlines()[-1])


_EVENTS = (
    "open(os.path.join({home!r}, '.vault-token'), 'w').write('t')",
    "os.unlink(os.path.join({home!r}, '.netrc'))",
    "p = os.path.join({home!r}, '.netrc'); open(p + '.n', 'w').write('n'); os.replace(p + '.n', p)",
)


@pytest.mark.parametrize("event", _EVENTS, ids=["appears", "unlinked", "replaced"])
def test_a_mask_that_changed_during_the_run_is_not_counted(event: str) -> None:
    with tempfile.TemporaryDirectory(prefix="prop7-") as made:
        out = _verify(Path(made).resolve(), event)
    assert out.get("status") != "VERIFIED", out
    assert "CREDENTIAL_MASK_CHANGED" in json.dumps(out), out


@settings(max_examples=1, deadline=None)
@given(st.just("pass"))
def test_the_same_run_with_no_host_event_is_verified(event: str) -> None:
    with tempfile.TemporaryDirectory(prefix="prop7-") as made:
        out = _verify(Path(made).resolve(), event)
    assert out.get("status") == "VERIFIED", json.dumps(out)

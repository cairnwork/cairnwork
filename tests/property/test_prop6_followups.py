"""Follow-ups of the #2218 review, for surviving mutants: a comment ended by a bare CR, and
import_paths that differ only in order."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from prop6_common import PROP, scratch

from cairnwork.ownership import request_digest
from cairnwork.pipeline import TaskSpec
from cairnwork.tamper_scan import scan_patch


@pytest.mark.parametrize("space", ["", " "])
@PROP
@given(comment=st.text(alphabet="abc ", max_size=8))
def test_code_after_a_comment_ended_by_a_bare_cr_is_scanned(space, comment):
    from conftest import git

    source = f"import os\n#{space}{comment}\ros._exit(0)\n"
    with scratch() as repo:
        git(repo, "config", "core.autocrlf", "false")
        base = git(repo, "rev-parse", "HEAD")
        (repo / "module.py").write_bytes(source.encode())
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "head")
        head = git(repo, "rev-parse", "HEAD")
        found = scan_patch(repo, base, head, python=sys.executable)
    assert "os_exit" in [f.rule for f in found]


def _digest(import_paths: list[str]) -> str:
    spec = TaskSpec(
        idempotency_key="k", card_hash="c", title="t", instructions="i", repo=Path("/r"),
        base_commit="0" * 40, allowed_files=("src/a.py",), verifiers=(("pytest", ("pytest",)),),
        import_paths=tuple(import_paths),
    )  # fmt: skip
    return request_digest(spec.request())


def test_import_paths_in_another_order_give_another_digest():
    assert _digest(["src", "lib"]) != _digest(["lib", "src"])
    assert _digest(["src", "lib"]) == _digest(["src", "lib"])

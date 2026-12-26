"""Two fixed refusals that surfaced as exceptions on the parent, judged here as behaviour
(3e3097bd82 #1876, 8029dc4e8d #923): an exception on the old code is turned into a value, so the
parent fails an assertion instead of crashing the test.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import pytest


@pytest.mark.parametrize("leaf", ["attempt", "a-v1", "work tree"])
def test_a_run_dir_spelled_through_a_link_is_accepted_as_its_realpath(tmp_path, leaf):
    from cairnwork.proc_cwd import scope

    top = Path(os.path.realpath(tmp_path))
    root = top / "real" / "run"
    (root / leaf).mkdir(parents=True)
    (top / "link").symlink_to(top / "real")
    try:
        got: Any = scope([top / "link" / "run" / leaf], [root], resolve=True)
    except ValueError as exc:  # OutOfScope is a ValueError
        got = f"refused: {exc}"
    assert got == (str(root / leaf),)


def _nested(depth: int) -> list:
    value: list = []
    for _ in range(depth):
        value = [value]
    return value


@pytest.mark.parametrize(
    "value", [10**5000, _nested(100_000)], ids=["int-over-digit-limit", "nested-too-deeply"]
)
def test_a_stored_request_that_cannot_be_reserialised_reads_as_not_verified(value):
    from cairnwork import notary_verify

    request = {"acceptance_contract": {"n": value}}
    try:
        got: Any = notary_verify._is_verified(200, "VERIFIED", "VALID", {}, request, "sha256:00")
    except (ValueError, RecursionError) as exc:
        got = f"raised {type(exc).__name__}"
    assert got is False

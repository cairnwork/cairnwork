"""A start-up recovery whose reader has left ends, with the old venv back (#2210)."""

from __future__ import annotations

import os
import subprocess

import pytest
from test_setup_venv_rebuild import kept, python_seed, unchanged  # noqa: F401

pytestmark = pytest.mark.verifier_account


def test_a_recovery_whose_reader_left_ends(kept):  # noqa: F811
    old = kept.venv.parent / f".{kept.venv.name}.old"
    kept.venv.rename(old)  # what SIGKILL leaves: the old venv aside
    kept.venv.mkdir()  # and a partial one at the path
    reader, writer = os.pipe()
    os.close(reader)
    try:
        done = subprocess.run(
            kept.script,
            env=kept.env | {"FAIL": "python"},
            stdout=subprocess.DEVNULL,
            stderr=writer,
            timeout=60,
            check=False,
        )
    finally:
        os.close(writer)
    assert done.returncode != 0
    unchanged(kept)

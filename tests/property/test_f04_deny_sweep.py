"""F04 (leftover residue): a recorder killed mid-run leaves nothing a later recording keeps.

f424f48a97: starting ``deny_channel.recording()`` sweeps ``cairnwork-deny.*`` directories that a
killed recorder left in the temp dir: stale (untouched for over an hour), no live owner, a real
directory. Fresh ones, ones with a live owner pid, and non-matching names are never touched.
The temp dir is redirected to a private directory, so the real temp dir is not swept.
"""

from __future__ import annotations

import importlib
import os
import tempfile
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _need(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"parent commit does not contain {name}")
        raise


def _age(path: Path, seconds_old: float) -> None:
    stamp = time.time() - seconds_old
    for child in path.iterdir():
        os.utime(child, (stamp, stamp))
    os.utime(path, (stamp, stamp))


@settings(max_examples=25, deadline=None)
@given(
    st.integers(min_value=1, max_value=4),
    st.integers(min_value=1, max_value=3),
    st.booleans(),
    st.sampled_from([7300.0, 86400.0, 10**7]),
)
def test_a_new_recording_removes_stale_dead_leftovers_and_keeps_the_rest(
    stale_count: int, fresh_count: int, with_owner_file: bool, age: float
) -> None:
    deny_channel = _need("cairnwork.deny_channel")
    with tempfile.TemporaryDirectory(prefix="f04-deny-") as raw:
        root = Path(raw)
        stale, fresh = [], []
        for index in range(stale_count):
            leftover = root / f"cairnwork-deny.dead{index}"
            leftover.mkdir()
            (leftover / "stream.ndjson").write_text("x")
            if with_owner_file:
                (leftover / "owner.pid").write_text("2147483646\n")  # no such process
            _age(leftover, age)
            stale.append(leftover)
        for index in range(fresh_count):
            recent = root / f"cairnwork-deny.fresh{index}"
            recent.mkdir()
            (recent / "stream.ndjson").write_text("x")
            fresh.append(recent)
        live = root / "cairnwork-deny.live"
        live.mkdir()
        (live / "owner.pid").write_text(f"{os.getpid()}\n")
        _age(live, age)
        other = root / "unrelated-dir"
        other.mkdir()
        _age(other, age)

        previous = tempfile.tempdir
        tempfile.tempdir = str(root)
        try:
            with deny_channel.recording("f04", lambda argv, log: ""):
                pass
        finally:
            tempfile.tempdir = previous

        assert not any(path.exists() for path in stale), "stale dead leftovers were kept"
        assert all(path.exists() for path in fresh), "a recent directory was removed"
        assert live.exists(), "a directory with a live owner was removed"
        assert other.exists(), "an unrelated directory was removed"

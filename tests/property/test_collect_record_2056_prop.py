"""#2056 (Issue #2054): the verifier-side collect reason record is owner-only, its file count is
capped so a line stays short, and every line names its own attempt. (The planted-symlink half of
the fix is asserted in test_f02_path_resolution.py.)"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
from pathlib import Path
from types import SimpleNamespace

from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import collect_reason

CAP = 999_999  # the largest file count a line may carry
LINE_LIMIT = 120  # bytes: the longest word, a capped count and the id fit well inside this
WORDS = st.sampled_from([*sorted(collect_reason.REASON_WORDS), "collect-rc-2", "x y"])
COUNTS = st.one_of(
    st.integers(0, 3),
    st.integers(CAP - 2, CAP + 2),
    st.integers(CAP + 1, 10**300),
)


def _record(calls: list[tuple[str, int]], umask: int = 0o022) -> tuple[int, list[bytes]]:
    """Record every call into one fresh run area; return the file's mode and its lines."""
    with tempfile.TemporaryDirectory() as tmp:
        ctx = SimpleNamespace(run_root=Path(tmp) / "run")
        previous = os.umask(umask)
        try:
            for why, files in calls:
                collect_reason.record(ctx, why, files)
        finally:
            os.umask(previous)
        path = Path(tmp) / "collect-reasons.jsonl"
        return stat.S_IMODE(path.stat().st_mode), path.read_bytes().splitlines(keepends=True)


@settings(deadline=None)
@given(st.sampled_from([0o000, 0o002, 0o022, 0o077]), WORDS, st.integers(1, 3))
@example(0o000, "collect-timeout", 2)
def test_the_record_file_is_owner_only(umask: int, why: str, times: int) -> None:
    """The record is created 0600 whatever the umask allows, and stays so when appended to."""
    mode, lines = _record([(why, 1)] * times, umask)
    assert mode == 0o600
    assert len(lines) == times


@settings(deadline=None)
@given(WORDS, COUNTS)
@example("collect-timeout", CAP)
@example("collected-outside-the-targets", CAP + 1)
@example("collected-outside-the-targets", 10**300)
def test_the_file_count_is_capped_so_a_line_stays_short(why: str, files: int) -> None:
    """A count up to 999999 is written as is, a larger one as 999999; the line stays short."""
    _, lines = _record([(why, files)])
    assert len(lines) == 1
    assert json.loads(lines[0])["files"] == min(files, CAP)
    assert len(lines[0]) <= LINE_LIMIT


@settings(deadline=None)
@given(st.lists(st.tuples(WORDS, COUNTS), min_size=1, max_size=5))
@example([("collect-timeout", 1), ("collect-timeout", 1)])
def test_every_line_names_its_own_attempt(calls: list[tuple[str, int]]) -> None:
    """Each line carries a 12-hex-digit attempt id, different even for identical attempts."""
    _, lines = _record(calls)
    ids = [json.loads(line).get("attempt") for line in lines]
    assert len(ids) == len(calls)
    assert all(isinstance(i, str) and re.fullmatch(r"[0-9a-f]{12}", i) for i in ids), ids
    assert len(set(ids)) == len(ids)

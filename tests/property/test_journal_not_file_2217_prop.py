"""#2217: a journal that exists but is not a regular file is refused, never read as "none"."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork_attest.record import AttestError
from cairnwork_attest.statement import run_test_source

# "device" is /dev/null, which can only stand at the journal's path behind a link.
KINDS = ("directory", "full-directory", "fifo", "device")


def _put(state: Path, kind: str, hops: int, relative: bool) -> None:
    """Put a thing of `kind` at state/journal.sqlite, behind `hops` symbolic links."""
    journal = state / "journal.sqlite"
    target = state / "target" if hops else journal
    if kind == "device":
        target = Path(os.devnull)
    elif kind == "fifo":
        os.mkfifo(target)
    else:
        target.mkdir()
        if kind == "full-directory":
            (target / "journal.sqlite").write_bytes(b"")
    for hop in reversed(range(hops)):
        link = state / f"link{hop}" if hop else journal
        link.symlink_to(os.path.relpath(target, state.resolve()) if relative else target)
        target = link


@given(st.sampled_from(KINDS), st.integers(0, 3), st.booleans(), st.text(), st.text())
@example("directory", 0, False, "task-1", "a1")
@example("full-directory", 0, False, "task-1", "a1")
@example("fifo", 0, False, "task-1", "a1")
@example("directory", 1, True, "task-1", "a1")
@example("fifo", 2, False, "task-1", "a1")
@example("device", 1, False, "task-1", "a1")
def test_a_journal_that_is_not_a_regular_file_is_refused(
    kind: str, hops: int, relative: bool, task_id: str, attempt_id: str
) -> None:
    """Whatever the run's ids, a directory, FIFO or device at the journal's path, directly or
    through symbolic links, raises AttestError saying it is not a regular file."""
    if kind == "device":
        hops, relative = max(hops, 1), False
    with tempfile.TemporaryDirectory() as temp:
        state = Path(temp)
        _put(state, kind, hops, relative)
        with pytest.raises(AttestError, match="not a regular file"):
            run_test_source(state, task_id, attempt_id)

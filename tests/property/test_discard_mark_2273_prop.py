"""#2273 as a property: whatever part of a discarded private directory cannot be removed, what
stays keeps the attempt's marker (``verify_parts._stuck``), and nothing that could be removed
stays except ``run/``; an empty directory that stays is no leftover. Removal failures are real:
a directory without write permission keeps its child. Each example uses its own temp dir. The
order (``run/`` last, for a tree too deep) is in tests/test_discard_mark_2273.py."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import verify_parts
from cairnwork.run_tags import DISCARD_MARK
from cairnwork.run_tree import discard_private

AID = "a0123456789abcdef"
NAMES = st.sampled_from(["verifier.log", "guard", "copy", "base.log", "x", "run"])
ENTRY = st.tuples(NAMES, st.sampled_from(["file", "dir", "locked"]))


def _build(private: Path, entries) -> list[Path]:
    locked = []
    for name, kind in entries:
        path = private / name
        if kind == "file":
            path.write_text("a hidden test")
            continue
        path.mkdir()
        (path / "inside.log").write_text("a hidden test")
        if kind == "locked":
            locked.append(path)
    for path in locked:
        path.chmod(0o500)  # its child cannot be removed
    return locked


@given(st.lists(ENTRY, max_size=6, unique_by=lambda e: e[0]), st.booleans())
def test_what_a_discard_leaves_keeps_the_marker(entries, lock_private):
    with tempfile.TemporaryDirectory() as top:
        (root := Path(top) / "runs").mkdir()
        (private := root / f"{AID}-x-v1.abcd1234").mkdir()
        locked = _build(private, entries)
        try:
            if lock_private:
                os.chmod(root, 0o500)  # the directory itself cannot go
            discard_private(private)
            os.chmod(root, 0o700)
            left = set(os.listdir(private)) if private.exists() else set()
            if left:  # an empty directory that stays shows nothing and is no run/ (#2271)
                assert verify_parts._stuck(root, AID), sorted(left)
            assert left <= {p.name for p in locked} | {"run", DISCARD_MARK}
            assert bool(left) == verify_parts._stuck(root, AID)
        finally:
            os.chmod(root, 0o700)
            for path in locked:
                if path.exists():
                    path.chmod(0o700)

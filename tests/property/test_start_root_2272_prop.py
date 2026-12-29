"""#2272 as properties. A sidecar is state on disk: whatever bytes it holds, ``start_root_left``
names the attempt unless they spell an absolute run root under which nothing of the attempt
stays; and a root a run started with is named exactly while something of the run stays there.
Each example uses its own temp dir."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.verify_parts import START_ROOT, _stuck, mark_start, start_root_left

AID = "a0123456789abcdef"
LEFT = {
    "nothing": lambda r: None,
    "work": lambda r: (r / f"{AID}-x-v1.work").mkdir(),
    "private-run": lambda r: (r / f"{AID}-x-v1.abcd1234" / "run").mkdir(parents=True),
    "private-no-run": lambda r: (r / f"{AID}-x-v1.abcd1234").mkdir(),
}


def _marker(top: Path) -> Path:
    (runs := top / "verify-runs").mkdir()
    (marker := runs / AID).write_text("")
    return marker


@given(st.one_of(st.binary(max_size=300), st.binary(max_size=300).map(lambda b: b"/" + b)))
@example(b"/\x00x")  # the default profile draws no NUL after the slash
def test_a_sidecar_names_the_attempt_unless_it_spells_a_clean_absolute_root(data):
    with tempfile.TemporaryDirectory() as top:
        marker = _marker(Path(top))
        (marker.parent / f"{AID}.root").write_bytes(data)
        if start_root_left(marker) == []:
            root = Path(os.fsdecode(data))
            assert root.is_absolute() and not _stuck(root, AID), data


@given(st.sampled_from(sorted(LEFT)), st.booleans())
def test_the_start_root_is_named_exactly_while_something_of_the_run_stays(left, nested):
    with tempfile.TemporaryDirectory() as top:
        marker = _marker(Path(top))
        root = Path(top) / ("a/b/runs" if nested else "runs")
        root.mkdir(parents=True)
        fd = os.open(marker, os.O_RDWR)
        try:
            mark_start(fd, marker, SimpleNamespace(run_root=root))
        finally:
            os.close(fd)
        LEFT[left](root)
        stays = left in {"work", "private-run"}
        assert start_root_left(marker) == ([START_ROOT] if stays else [])

"""bwrap policy building and link scanning, run on any host (no bwrap needed).

Sources: 972551e0 (#93), 3e0242ed (#154), e7a1e95d (#1314, #1354).
"""

from __future__ import annotations

import contextlib
import os
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork_sandbox import bwrap

_NAME = st.from_regex(r"\A[a-z]{1,8}\Z")


@contextlib.contextmanager
def _tree() -> Iterator[Path]:
    """A scratch directory whose ancestors any uid can traverse (/tmp, not the per-user TMPDIR)."""
    top = Path(tempfile.mkdtemp(prefix="prop7-", dir="/tmp")).resolve()
    top.chmod(0o755)
    try:
        yield top
    finally:
        shutil.rmtree(top, ignore_errors=True)


@pytest.mark.parametrize("mode", [0o755, 0o711], ids=oct)
@pytest.mark.parametrize(
    "dirs", [{".ssh"}, {".aws"}, {".gnupg"}, {".ssh", ".aws", ".gnupg"}], ids=len
)
def test_the_account_policy_masks_every_reachable_credential(dirs: set[str], mode: int) -> None:
    with _tree() as top:
        home, work = top / "home", top / "work"
        for path in (home, work, *(home / d for d in dirs)):
            path.mkdir()
            path.chmod(mode)
        (home / ".netrc").write_text("x\n")
        text = bwrap.BACKEND.policy((), (work,), home=home, mask_home_credentials=False).text
        for name in dirs:
            assert f"--tmpfs\n{home}/{name}\n" in text
        assert f"--ro-bind\n/dev/null\n{home}/.netrc\n" in text


@settings(max_examples=15, deadline=None)
@given(_NAME, st.lists(_NAME.map(lambda n: f"note {n}"), min_size=1, max_size=3, unique=True))
def test_the_reason_of_a_failed_run_carries_its_policy_notes(vid: str, notes: list[str]) -> None:
    from cairnwork.reasons import explain  # absent in older source trees

    run = SimpleNamespace(
        spec=SimpleNamespace(verifier_id=vid),
        why="exit 1",
        notes=tuple(notes),
        observation=SimpleNamespace(passed=False),
    )
    said = explain([run])
    assert all(note in said for note in notes), said


@contextlib.contextmanager
def _after_first_listing(module: Any, change: Any) -> Iterator[None]:
    """Run ``change`` once, after the first directory listing the scan makes has been consumed."""
    real, done = os.scandir, []

    @contextlib.contextmanager
    def scandir(where: Any) -> Iterator[Any]:
        with real(where) as found:
            entries = list(found)
        if not done:
            done.append(True)
            change()
        yield iter(entries)

    with patch.object(module.os, "scandir", scandir):
        yield


@settings(max_examples=12, deadline=None)
@given(_NAME, _NAME)
def test_a_subtree_swapped_for_a_link_mid_scan_is_not_silently_missed(sub: str, leaf: str) -> None:
    from cairnwork_sandbox import bwrap_inner  # absent in older source trees

    with _tree() as top:
        base, empty = top / "cred", top / "empty"
        kept, moved = base / f"d-{sub}", base / f"m-{sub}"
        for path in (base, empty, kept):
            path.mkdir()
        (kept / leaf).symlink_to(top / "secret")

        def swap() -> None:
            kept.rename(moved)
            kept.symlink_to(empty)

        with _after_first_listing(bwrap_inner, swap):
            links, _ = bwrap_inner._links_in(str(base))
        assert str(moved / leaf) in links, links

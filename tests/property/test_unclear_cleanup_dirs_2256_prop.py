"""#2256 as a property: while an attempt's processes are not shown gone, the cleanup of the
verifier account's run root removes no directory, whatever the tree and whoever made what, also
when the account's own delete fails: a later look ties a hidden process to the attempt by the
directory it works in. Files and links go (never followed). The account is a fake whose
``remove`` always fails; its entries are the ones ``verify_cleanup._owner`` calls foreign."""

from __future__ import annotations

import errno
import os
import stat
import tempfile
from pathlib import Path
from typing import Any, cast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import verify_cleanup
from cairnwork.verifier_account import VerifierAccountError

AID = "a0123456789abcdef"
TOPS = {  # one run directory of each kind
    "checkout": f"{AID}-v-v1.work",
    "private": f"{AID}-b-v1.abc",  # not evidence: all of it goes
    "core-private": f"{AID}-v-v1.abc",  # its verify log stays, only run/ goes
    "clone": f"{AID}-v-v1",
}
MODES = st.sampled_from([0o700, 0o711, 0o750, 0o2770, 0o3770])
WHERE = st.lists(st.sampled_from(["d", "e"]), max_size=2)
KINDS = ["dir", "file", "stuck", "link"]  # stuck: a file the owner cannot delete
ENTRY = st.tuples(WHERE, st.sampled_from(KINDS), st.booleans())  # the bool: the account's


class _Account:
    user = ""

    def __init__(self, root: Path) -> None:
        self.run_root = root

    def remove(self, path: Path) -> None:
        raise VerifierAccountError("timed out")


def _snapshot(root: Path) -> tuple[dict[Path, int], set[Path]]:
    """Directories with their modes, and everything else (links not followed)."""
    dirs, others = {}, set()
    for here, dirnames, files in os.walk(root):
        for name in dirnames + files:
            path = Path(here, name)
            mode = path.lstat().st_mode
            if stat.S_ISDIR(mode):
                dirs[path] = stat.S_IMODE(mode)
            else:
                others.add(path)
    return dirs, others


def _build(base: Path, entries, outside: Path) -> tuple[set[Path], set[Path]]:
    """The account's entries and the undeletable files made below ``base``."""
    theirs, stuck, modes = set(), set(), {base: 0o3770}
    base.mkdir(parents=True)
    for index, ((where, kind, foreign), mode) in enumerate(entries):
        parent = base
        for name in where:
            parent = parent / name
            parent.mkdir(exist_ok=True)
            modes.setdefault(parent, 0o750)
        path = parent / f"{kind}{index}"
        if kind == "dir":
            path.mkdir()
            modes[path] = mode
        elif kind == "link":
            path.symlink_to(outside)
        else:
            path.write_text("a hidden test")
        if foreign:
            theirs.add(path)
        if kind == "stuck":
            stuck.add(path)
    for path, mode in modes.items():
        path.chmod(mode)
    return theirs, stuck


@given(st.sampled_from(sorted(TOPS)), st.lists(st.tuples(ENTRY, MODES), max_size=6))
def test_an_unclear_cleanup_removes_no_directory(kind, entries):
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        (root := Path(tmp) / "acct").mkdir()
        (outside := Path(tmp) / "outside").mkdir()
        (outside / "kept").write_text("x")
        top = root / TOPS[kind]
        base = top / "run" if kind == "core-private" else top
        theirs, stuck = _build(base, entries, outside)
        if kind == "core-private":
            (top / verify_cleanup.EVIDENCE_MARK).touch()
            (top / "verifier.log").write_text("log")
        evidence = {top / verify_cleanup.EVIDENCE_MARK, top / "verifier.log"}
        real_unlink, real_owner = os.unlink, verify_cleanup._owner

        def unlink(path, *args, **kwargs):
            if os.path.basename(os.fspath(path)).startswith("stuck"):
                raise PermissionError(errno.EPERM, "x")
            return real_unlink(path, *args, **kwargs)

        patch.setattr(os, "unlink", unlink)
        patch.setattr(verify_cleanup, "_owner", lambda p: -1 if p in theirs else real_owner(p))
        before, _ = _snapshot(root)

        held = verify_cleanup._remove_account_leftovers(cast(Any, _Account(root)), AID, False)

        after, others = _snapshot(root)
        assert set(after) == set(before), "a directory a process may work in was removed"
        if theirs:  # not emptied and shut: the account must still get in as before
            assert after == before
        assert others - evidence == stuck
        assert bool(held) == bool(stuck)
        assert (outside / "kept").read_text() == "x"

        patch.setattr(os, "unlink", real_unlink)
        assert verify_cleanup._remove_account_leftovers(cast(Any, _Account(root)), AID, True) == []
        assert not base.exists() and (outside / "kept").exists()

"""#1843 (#1823): when the look for a notary's -wal fails, only "not found" means there is none.
Any other OS error is BAD_STATE, names the -wal and the error, at every entry that probes the
notary; a -wal that can be seen is WAL mode. Nothing beside the notary is written. The look is made
to fail by patching os.stat, so root and the interpreter do not matter. (The ledger half of #1843
is in test_f15_unreadable_failclosed.)"""

from __future__ import annotations

import errno
import os
import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import notary_migrate
from cairnwork.intake_request import IntakeRefused

ABSENT = (errno.ENOENT, errno.ENOTDIR)
CODES = st.sampled_from(
    [*ABSENT, errno.EACCES, errno.EPERM, errno.EIO, errno.ESTALE, errno.ELOOP, errno.ENAMETOOLONG]
)
ENTRIES = st.sampled_from(["refuse_unmigrated", "migrate_notary"])
REASONS = st.text(alphabet="abcdefghijklmnopqrstuvwxyz -", min_size=1, max_size=20)


def _blank(directory: str) -> Path:
    """A database file with no schema object: not empty, so the probe goes on to the -wal."""
    path = Path(directory).resolve() / "notary.sqlite"
    db = sqlite3.connect(path)
    db.execute("create table t(x)")
    db.execute("drop table t")
    db.commit()
    db.close()
    return path


def _outcome(entry: str, path: Path) -> tuple[str, str]:
    """(refusal code or "PASSED", its text) for a public entry that probes the notary."""
    try:
        getattr(notary_migrate, entry)(path)
    except (IntakeRefused, notary_migrate.NotaryError) as exc:
        return exc.code, str(exc)
    return "PASSED", ""


@given(ENTRIES, CODES, REASONS, st.booleans())
@example("refuse_unmigrated", errno.EACCES, "permission denied", False)  # the bug: read as no -wal
@example("migrate_notary", errno.EACCES, "permission denied", True)
@example("refuse_unmigrated", errno.ENOENT, "no such file", False)
def test_only_not_found_means_there_is_no_wal(entry, code, reason, linked):
    with tempfile.TemporaryDirectory() as directory:
        path = _blank(directory)
        given_path = path
        if linked:  # the -wal that matters is the one beside the real file
            given_path = path.with_name("link.sqlite")
            given_path.symlink_to(path)
        wal = path.with_name(path.name + "-wal")
        before = sorted(os.listdir(path.parent)), path.read_bytes()
        real = os.stat
        looked: list[str] = []

        def stat(target, *args, **kwargs):
            if isinstance(target, (str, os.PathLike)) and os.fspath(target) == str(wal):
                looked.append(str(target))
                raise OSError(code, reason, str(wal))  # OSError picks the subclass from code
            return real(target, *args, **kwargs)

        with mock.patch.object(os, "stat", stat):
            got, text = _outcome(entry, given_path)
        assert looked, "the -wal beside the real file was never looked for"
        if code in ABSENT:
            passed = "PASSED" if entry == "refuse_unmigrated" else "NOTARY_MISSING"
            assert got == passed, f"a missing -wal refused: {got} {text}"
        else:
            assert got == "BAD_STATE", f"a -wal that cannot be seen read as {got}: {text}"
            assert str(wal) in text and reason in text
        assert (sorted(os.listdir(path.parent)), path.read_bytes()) == before


@given(ENTRIES, st.binary(max_size=40))
@example("refuse_unmigrated", b"")  # an empty -wal is still there
def test_a_wal_that_can_be_seen_is_wal_mode(entry, content):
    with tempfile.TemporaryDirectory() as directory:
        path = _blank(directory)
        wal = path.with_name(path.name + "-wal")
        wal.write_bytes(content)
        got, text = _outcome(entry, path)
        assert got == "NOTARY_SCHEMA_MISMATCH", f"{got} {text}"
        assert "WAL mode" in text
        assert wal.read_bytes() == content

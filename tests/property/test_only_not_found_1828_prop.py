"""#1828 (#1823) as a property: an existence check on owner state or on a base run's entry reads
"absent" only for "not found". Any other OS error from the lookup is raised or refused, never
answered as if nothing were there. The lookup is made to fail by patching os.stat, os.lstat and
os.path.realpath, so root and the interpreter do not matter. (The mode-0 bytecode half needs real
file modes and is not here.)"""

from __future__ import annotations

import errno
import os
import sqlite3
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_overlay, deferred_store, intake_config, intake_request, issue_runner
from cairnwork.collected_names import CollectedRecord
from cairnwork.runtime_reach import check_runtime_reach, resolve_record

ABSENT = (errno.ENOENT, errno.ENOTDIR)
# ELOOP: pathlib answers "no" for it on every Python; EACCES and EIO on some versions
OTHER = [errno.ELOOP, errno.EACCES, errno.EIO, errno.ENAMETOOLONG, errno.ESTALE]
CODES = st.sampled_from([*ABSENT, *OTHER])
SHA = "a" * 40
SITES = ["config", "bundle", "burned", "requests", "ledger", "issue"]


def _failing(path: Path, code: int) -> Any:
    """os.stat and os.lstat fail with ``code`` for exactly ``path``."""

    def fake(real):
        def look(target, *args, **kwargs):
            if isinstance(target, (str, os.PathLike)) and os.fspath(target) == str(path):
                raise OSError(code, os.strerror(code), str(path))
            return real(target, *args, **kwargs)

        return look

    return mock.patch.multiple(os, stat=fake(os.stat), lstat=fake(os.lstat))


def _site(site: str, top: Path) -> tuple[Path, Any]:
    """(the path the check looks up, the check); what it looks for is there."""
    if site == "config":
        path = top / "config.json"
        path.write_text("{}")
        return path, lambda: intake_config.stored_config(path)
    if site == "bundle":
        store = deferred_store.DeferredStore(top)
        path = store.bundle(SHA)
        path.write_text("x")
        return path, lambda: store.has(SHA)
    if site == "burned":
        (top / SHA).write_text("")
        return top / SHA, lambda: deferred_store.DeferredStore._reject_known(top, SHA, top)
    if site == "issue":
        intake: Any = SimpleNamespace(state=top)
        path = issue_runner._record_path(intake, "o/r", 1)
        path.parent.mkdir()
        path.write_text('{"task_id": "t"}')
        return path, lambda: issue_runner._recall(intake, "o/r", 1)
    with sqlite3.connect(top / "ownership.sqlite") as db:  # a bound task, its requests/ gone
        db.execute("create table task_ownership (task_id text)")
        db.execute("insert into task_ownership values ('t')")
    db.close()
    name = "requests" if site == "requests" else "ownership.sqlite"
    return top / name, lambda: intake_request.check_requests(top)


@given(st.sampled_from(SITES), CODES)
@example("burned", errno.ELOOP)  # the bug: an unreadable mark read as never exposed
@example("ledger", errno.EACCES)  # an unreadable ledger read as no bound task
@example("issue", errno.ELOOP)
@example("bundle", errno.ENOENT)
def test_only_not_found_reads_as_absent(site, code):
    with tempfile.TemporaryDirectory() as made, pytest.MonkeyPatch.context() as patch:
        patch.setattr(deferred_store, "commit_present", lambda repo, sha: False)
        path, check = _site(site, Path(made).resolve())
        raised, got = None, None
        with _failing(path, code):
            try:
                got = check()
            except (OSError, intake_request.IntakeRefused) as exc:
                raised = exc
    drawn = f"{site} {errno.errorcode[code]}: got={got!r} raised={raised!r}"
    absent: dict[str, Any] = {"config": {}, "bundle": False, "burned": None, "issue": None}
    if site in ("requests", "ledger"):
        if code in ABSENT and site == "ledger":
            assert raised is None, drawn
        else:  # an absent requests/ with a bound task is refused too
            assert isinstance(raised, intake_request.IntakeRefused), drawn
            assert raised.code == "BAD_STATE", drawn
    elif code in ABSENT:
        assert raised is None and got == absent[site], drawn
    else:
        assert isinstance(raised, OSError) and raised.errno == code, drawn


@given(st.sampled_from(OTHER[1:]), st.sampled_from(["sys_path", "plugin"]), st.booleans())
@example(errno.EACCES, "sys_path", True)  # the bug: kept as spelled, so nothing matched
@example(errno.EACCES, "plugin", True)
@example(errno.EACCES, "sys_path", False)
def test_an_unresolvable_base_entry_in_the_checkout_refuses(code, kind, inside):
    with tempfile.TemporaryDirectory() as made:
        top = Path(made).resolve()
        root = top / "co"
        root.mkdir()
        entry = str((root if inside else top) / "closed" / "inner")
        plugins = (("p", entry),) if kind == "plugin" else ()
        paths = (entry,) if kind == "sys_path" else ()
        record = CollectedRecord(frozenset(), plugins, paths, ())
        real = os.path.realpath

        def realpath(path, *, strict=False):
            if strict and os.fspath(path) == entry:
                raise OSError(code, os.strerror(code), entry)
            return real(path, strict=strict)

        refused = False
        with mock.patch.object(os.path, "realpath", realpath):
            try:
                check_runtime_reach(resolve_record(record, root), ["data/lib.zip"])
            except deferred_overlay.TestCommitRejected:
                refused = True
        assert refused is inside, f"{errno.errorcode[code]} {kind} inside={inside}: {refused}"

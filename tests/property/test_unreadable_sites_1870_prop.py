"""#1870 (#1823): the journal, bundle, grafts and snapshot-index looks read only "not found" as
absent; any other OS error is raised (the attest statement step reports ERROR and writes nothing).
The look is made to fail by patching os.stat and os.lstat, so root and the interpreter do not
matter."""

from __future__ import annotations

import contextlib
import errno
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import lineage
from cairnwork.snapshot import snapshot_candidate
from cairnwork.workspace import CandidateRejected, create_attempt_clone
from cairnwork_attest import on_verified
from cairnwork_attest.statement import run_test_source

ABSENT = (errno.ENOENT, errno.ENOTDIR)
CODES = st.sampled_from(
    [*ABSENT, errno.EACCES, errno.EPERM, errno.EIO, errno.ESTALE, errno.ELOOP, errno.ENAMETOOLONG]
)


@contextlib.contextmanager
def _failing_look(target: Path, code: int):
    """stat and lstat of ``target`` fail with ``code``; yields the list of looks made."""
    looked: list[str] = []

    def guard(real):
        def inner(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(target):
                looked.append(str(path))
                raise OSError(code, os.strerror(code), str(target))
            return real(path, *args, **kwargs)

        return inner

    with mock.patch.object(os, "stat", guard(os.stat)):
        with mock.patch.object(os, "lstat", guard(os.lstat)):
            yield looked


@contextlib.contextmanager
def _directory():
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory).resolve()


@given(CODES, st.booleans())
@example(errno.EACCES, True)  # the bug: an unreadable journal read as "none"
@example(errno.ENOENT, False)
def test_only_a_missing_journal_is_none(code, there):
    with _directory() as state:
        journal = state / "journal.sqlite"
        if there:
            journal.write_bytes(b"x")
        with _failing_look(journal, code) as looked:
            try:
                got: object = run_test_source(state, "task-1", "a1")
            except OSError as exc:
                got = exc.errno
        assert looked
        assert got == ("none" if code in ABSENT else code), f"journal look {code} gave {got!r}"


@given(CODES)
@example(errno.EACCES)  # the bug: the statement step went on to write the bundle
@example(errno.ENOENT)
def test_the_statement_step_writes_only_when_the_bundle_is_not_found(code):
    key = Ed25519PrivateKey.generate()
    with _directory() as state:
        bundle = state / "task-1-a1.bundle.json"
        args = SimpleNamespace(state=str(state), task_id="task-1", attempt_id="a1", candidate="c")
        pubkey = on_verified._Key(state / "pub.pem")
        with (
            mock.patch.object(on_verified, "verify_record", lambda *a, **k: SimpleNamespace()),
            mock.patch.object(on_verified, "load_private_key", lambda *a, **k: key),
            mock.patch.object(on_verified, "_build_envelope", lambda *a, **k: {}),
            _failing_look(bundle, code) as looked,
        ):
            step = on_verified._statement_step(args, bundle, pubkey)  # type: ignore[arg-type]
        assert looked
        want = "OK" if code in ABSENT else "ERROR"
        assert step.code == want, f"bundle look {code} gave {step.code}: {step.detail}"
        assert os.path.lexists(bundle) == (code in ABSENT)


@given(CODES, st.booleans())
@example(errno.EACCES, True)  # the bug: unreadable grafts read as no grafts
@example(errno.ENOENT, False)
def test_only_a_missing_grafts_file_passes(code, there):
    with _directory() as clone:
        grafts = clone / "info" / "grafts"
        grafts.parent.mkdir()
        if there:
            grafts.write_bytes(b"")
        with (
            mock.patch.object(lineage, "run_git", lambda *a, **k: "info/grafts\n"),
            _failing_look(grafts, code) as looked,
        ):
            try:
                lineage.refuse_grafts(clone)
                got = None
            except OSError as exc:
                got = exc.errno
        assert looked
        assert got == (None if code in ABSENT else code), f"grafts look {code} gave {got!r}"


def _git(repo: Path, *args: str) -> str:
    command = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@e", *args]
    return subprocess.run(command, check=True, capture_output=True, text=True).stdout.strip()


@given(CODES)
@example(errno.EACCES)  # the bug: unreadable index path read as free
@example(errno.ENOENT)
def test_only_a_missing_snapshot_index_lets_the_snapshot_start(code):
    with _directory() as root:
        repo = root / "repo"
        repo.mkdir()
        _git(repo, "init", "-q")
        (repo / "a.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "base")
        base = _git(repo, "rev-parse", "HEAD")
        attempt = create_attempt_clone(repo, base, root / "att", "a1")
        with _failing_look(attempt.path.parent / "a1.index", code) as looked:
            try:
                snapshot_candidate(repo, attempt, ("a.py",), python=sys.executable)
                got: object = "committed"
            except CandidateRejected as exc:
                got = exc.code
            except OSError as exc:
                got = exc.errno
        assert looked
        # nothing was edited, so a snapshot that does start ends NO_COMMIT
        want = "NO_COMMIT" if code in ABSENT else code
        assert got == want, f"index look {code} gave {got!r}"

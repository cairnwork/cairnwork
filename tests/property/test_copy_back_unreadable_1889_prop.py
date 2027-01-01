"""#1889 (Closes #1887): ``agy_shim._safe_copy_back`` deletes a caller's file only when the
worker's source is truly absent. Any other error on the source side makes it answer False and
leaves the caller's file as it was. Both halves of the fix are asserted: an ``lstat`` that fails
with something other than "not found" (a permission or I/O error injected at ``os.stat`` and
``os.lstat`` so that it holds under root, or a real "not a directory" where a parent of the path
is a file in the checkout), and a source that stats but cannot be opened, whose error is answered
instead of raised. The controls: an absent source, with or without its parent directory, still
removes the caller's file, and a readable one is still copied."""

from __future__ import annotations

import builtins
import errno
import io
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from experimental.local_worker import agy_shim

_NAME = st.from_regex(r"f_[a-z0-9]{1,6}", fullmatch=True)
_DIRS = st.lists(_NAME, max_size=2)
_BODY = st.binary(max_size=40)
_ERRNOS = st.sampled_from([errno.EACCES, errno.EPERM, errno.EIO, errno.ESTALE])


@contextmanager
def _trees(rel: str, caller: bytes) -> Iterator[tuple[Path, Path]]:
    """A checkout and a caller directory, the caller holding ``rel``."""
    with tempfile.TemporaryDirectory() as tmp:
        checkout, cwd = Path(tmp) / "checkout", Path(tmp) / "cwd"
        checkout.mkdir()
        (cwd / rel).parent.mkdir(parents=True)
        (cwd / rel).write_bytes(caller)
        yield checkout, cwd


def _write(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(body)


def _failing(real, denied: Path, code: int):
    """``real``, except that it fails with ``code`` on exactly the ``denied`` path."""

    def call(path, *args, **kwargs):
        if isinstance(path, str | os.PathLike) and os.fspath(path) == str(denied):
            raise OSError(code, os.strerror(code), str(denied))
        return real(path, *args, **kwargs)

    return call


@given(dirs=_DIRS, name=_NAME, caller=_BODY, worker=_BODY, code=_ERRNOS)
@example(dirs=[], name="f_a", caller=b"caller\n", worker=b"worker\n", code=errno.EACCES)
def test_a_source_that_cannot_be_statted_is_a_failure_not_a_deletion(
    dirs, name, caller, worker, code
):
    rel = "/".join([*dirs, name])
    with _trees(rel, caller) as (checkout, cwd):
        _write(checkout / rel, worker)
        with pytest.MonkeyPatch.context() as patch:
            for attr in ("stat", "lstat"):
                patch.setattr(os, attr, _failing(getattr(os, attr), checkout / rel, code))
            answer = agy_shim._safe_copy_back(checkout, cwd, [rel])
        assert (cwd / rel).is_file(), "the caller's file was deleted"
        assert (cwd / rel).read_bytes() == caller
        assert answer is False


@given(dirs=_DIRS, parent=_NAME, name=_NAME, caller=_BODY)
@example(dirs=[], parent="f_a", name="f_b", caller=b"caller\n")
def test_a_parent_that_is_a_file_in_the_checkout_keeps_the_callers_file(dirs, parent, name, caller):
    blocker = "/".join([*dirs, parent])
    rel = f"{blocker}/{name}"
    with _trees(rel, caller) as (checkout, cwd):
        _write(checkout / blocker, b"now a file\n")
        answer = agy_shim._safe_copy_back(checkout, cwd, [rel])
        assert (cwd / rel).is_file(), "the caller's file was deleted"
        assert (cwd / rel).read_bytes() == caller
        assert answer is False


@given(dirs=_DIRS, name=_NAME, caller=_BODY, worker=_BODY, code=_ERRNOS)
@example(dirs=[], name="f_a", caller=b"caller\n", worker=b"worker\n", code=errno.EACCES)
def test_a_source_that_cannot_be_opened_is_answered_not_raised(dirs, name, caller, worker, code):
    rel = "/".join([*dirs, name])
    with _trees(rel, caller) as (checkout, cwd):
        _write(checkout / rel, worker)
        with pytest.MonkeyPatch.context() as patch:
            for module in (builtins, io):
                patch.setattr(module, "open", _failing(module.open, checkout / rel, code))
            answer = agy_shim._safe_copy_back(checkout, cwd, [rel])
        assert answer is False
        assert (cwd / rel).read_bytes() == caller
        # The same trees without the fault: the worker's bytes do come back.
        assert agy_shim._safe_copy_back(checkout, cwd, [rel]) is True
        assert (cwd / rel).read_bytes() == worker


@given(dirs=_DIRS, name=_NAME, caller=_BODY, keep_parent=st.booleans())
@example(dirs=[], name="f_a", caller=b"caller\n", keep_parent=True)
@example(dirs=["f_d"], name="f_a", caller=b"caller\n", keep_parent=False)
def test_a_truly_absent_source_still_removes_the_callers_file(dirs, name, caller, keep_parent):
    rel = "/".join([*dirs, name])
    with _trees(rel, caller) as (checkout, cwd):
        if keep_parent:
            (checkout / rel).parent.mkdir(parents=True, exist_ok=True)
        assert agy_shim._safe_copy_back(checkout, cwd, [rel]) is True
        assert not (cwd / rel).exists()

"""#1921 (Closes #1882): a path Cairnwork cannot look at is not a path that is not there. At six
sites a stat that fails with an error other than "not found" is raised or reported as unreadable:
the tests index, the attempt clone path, the ACCEPTING flag and the canary log raise the OSError;
the attest state directory answers ``KEY_UNREADABLE`` and the notary database
``RECORD_UNREADABLE``. The other half: a missing path, or one below a plain file, is still
absent, and a path that is there is still found (the control).

The errors are real ones from the filesystem: a directory with mode 000 (left out for root, which
it does not stop), a symlink loop and a name longer than 255 bytes. Only what follows each check
is replaced, so "the check let it through" is visible."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_tests, intake, verifier_exec, workspace
from cairnwork_attest import keys, record

_UNREADABLE = {"loop": errno.ELOOP, "long": errno.ENAMETOOLONG}
if os.geteuid() != 0:
    _UNREADABLE["denied"] = errno.EACCES
_ABSENT = ("missing", "below-file")
_SITES = ("index", "clone", "accepting", "canary", "keys", "record")


class _Passed(Exception):
    """The existence check let the call through to what follows it."""


def _passed(*_args, **_kwargs):
    raise _Passed


def _parent(top: Path, kind: str) -> Path:
    """A directory path of the given kind; "there" and "denied" are real directories."""
    parent = top / ("n" * 256 if kind == "long" else "p")
    if kind in ("there", "denied"):
        parent.mkdir()
    elif kind == "loop":
        parent.symlink_to(parent.name)
    elif kind == "below-file":
        parent.write_text("")
    return parent


def _call(site: str, parent: Path, name: str, there: bool):
    """Put the thing the site looks for below ``parent`` (when ``there``), then run the site."""
    if site == "index":
        if there:
            (parent / f"{name}.tests.index").touch()
        return deferred_tests.lay_tests_over(parent, "c", "t", (), name, parent)
    if site == "clone":
        if there:
            (parent / name).mkdir()
        return workspace.create_attempt_clone(parent, "a" * 40, parent, name)
    if site == "accepting":
        if there:
            (parent / "ACCEPTING").touch()
        return intake.Intake(parent).accepting()
    if site == "canary":
        if there:
            (parent / name).write_text(name)
        return verifier_exec._canary("py", None, parent, {}, None, None, [], parent / name)
    if site == "keys":
        if there:
            (parent / name).mkdir()
        return keys.generate_keypair(parent / name)
    if there:
        (parent / name).touch()
    return record.read_record(parent / name, "task", "attempt")


def _check_unreadable(site: str, parent: Path, name: str, number: int) -> None:
    coded: dict[str, tuple[type[record.AttestError], str]] = {}
    coded["keys"] = (keys.KeyFileError, "KEY_UNREADABLE")
    coded["record"] = (record.RecordNotFound, "RECORD_UNREADABLE")
    if site not in coded:
        with pytest.raises(OSError) as raised:
            _call(site, parent, name, False)
        assert raised.value.errno == number
        assert raised.value.__context__ is None  # from the check, not from what follows it
        return
    error, code = coded[site]
    with pytest.raises(error) as refused:
        _call(site, parent, name, False)
    assert refused.value.code == code
    cause = refused.value.__cause__
    assert isinstance(cause, OSError) and cause.errno == number


def _check_looked(site: str, parent: Path, name: str, there: bool) -> None:
    if site == "accepting":
        assert _call(site, parent, name, there) is there
    elif site == "canary":
        assert _call(site, parent, name, there) == (name if there else "")
    elif site == "index":
        if there:
            with pytest.raises(deferred_tests.TestCommitRejected, match="already exists"):
                _call(site, parent, name, there)
        else:  # below a file, the finally's unlink raises over what follows the check
            with pytest.raises((_Passed, NotADirectoryError)) as stopped:
                _call(site, parent, name, there)
            past = stopped.value
            assert isinstance(past, _Passed) or isinstance(past.__context__, _Passed)
    elif site == "clone":
        if there:
            with pytest.raises(workspace.WorkspaceError, match="already exists"):
                _call(site, parent, name, there)
        else:
            with pytest.raises(_Passed):
                _call(site, parent, name, there)
    elif site == "keys":
        if there:
            public = _call(site, parent, name, there)
            assert keys.private_key_path(parent / name).is_file() and public is not None
        else:
            with pytest.raises(keys.KeyFileError) as refused:
                _call(site, parent, name, there)
            assert refused.value.code == "STATE_DIR_NOT_FOUND"
    elif there:
        with pytest.raises(_Passed):
            _call(site, parent, name, there)
    else:
        with pytest.raises(record.RecordNotFound) as missing:
            _call(site, parent, name, there)
        assert missing.value.code == "RECORD_NOT_FOUND"


@pytest.mark.parametrize("site", _SITES)
@given(
    kind=st.sampled_from((*_UNREADABLE, *_ABSENT, "there")),
    name=st.from_regex(r"[a-z][a-z0-9]{0,11}", fullmatch=True),
)
@example(kind="long", name="a1")  # cannot look: never "not there"
@example(kind="denied" if "denied" in _UNREADABLE else "loop", name="a1")
@example(kind="below-file", name="a1")  # NotADirectoryError is still "not there"
@example(kind="there", name="a1")  # the control
def test_only_not_found_reads_as_absent(site: str, kind: str, name: str) -> None:
    # Before Python 3.13, read_record's resolve() raises RuntimeError on a loop, ahead of the check.
    if site == "record" and kind == "loop":
        kind = "long"
    top = Path(tempfile.mkdtemp(prefix="p1921-")).resolve()
    parent = top / "p"
    try:
        parent = _parent(top, kind)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(deferred_tests, "overlay_tree", _passed)
            patch.setattr(workspace, "run_git", _passed)
            patch.setattr(verifier_exec, "_execute", lambda *_args: None)
            patch.setattr(record, "_fetch_row", _passed)
            if kind == "denied":
                parent.chmod(0)
            if kind in _UNREADABLE:
                _check_unreadable(site, parent, name, _UNREADABLE[kind])
            else:
                _check_looked(site, parent, name, kind == "there")
    finally:
        if kind == "denied":
            parent.chmod(0o700)
        shutil.rmtree(top, ignore_errors=True)

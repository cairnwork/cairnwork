"""#1949 (Refs #1844): at the three places the intake path wants a directory (the state directory
of ``Intake.in_flight``, the mirror of ``Intake.submit`` and of ``verify_candidate._source``), a
path that cannot be looked at is refused with the reason the OS gave; only a path that is not there
(or is not a directory) is said not to exist, and a readable directory passes. The path and the
reason are shown escaped."""

from __future__ import annotations

import errno
import os
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import assume, example, given
from hypothesis import strategies as st

from cairnwork import intake as intake_module
from cairnwork import verify_candidate as vc
from cairnwork.intake import Intake, IntakeRefused
from cairnwork.textclean import shown

_SITES = {
    "submit": ("BAD_CONFIG", "mirror"),
    "source": ("BAD_CONFIG", "mirror"),
    "in_flight": ("BAD_STATE", "state directory"),
}
# file names, with characters a refusal must escape
_TAILS = st.text(alphabet="ab '\\\n\x1b\u00e9\u202e", max_size=8)


class _Passed(Exception):
    """Raised where ``submit`` goes on once the mirror is taken as a directory."""


def _passed(*_a: object) -> None:
    raise _Passed


def _call(site: str, root: Path, path: Path) -> Any:
    """Run the real method of one site with ``path`` as the directory it wants."""
    if site == "in_flight":
        return Intake(path).in_flight()
    config = {"mirror": str(path), "verifier_python": "/py", "test_roots": [], "import_paths": []}
    fake: Any = SimpleNamespace(state=root, config=lambda: config, test_store=lambda: None)
    if site == "source":
        return vc._source(fake, root / "repo")
    # a real request: submit's own task_from_payload is never patched (tests/test_lazy_names.py)
    payload = {
        "idempotency_key": "k",
        "card_hash": "c",
        "title": "t",
        "instructions": "i",
        "repo": str(root),
        "base_commit": "0" * 40,
        "allowed_files": ["a.py"],
        "verifiers": [["v", ["true"]]],
    }
    with pytest.MonkeyPatch.context() as patch:  # what submit does before and after the mirror
        patch.setattr(intake_module, "refuse_unmigrated", lambda _p: None)
        patch.setattr(intake_module, "check_task", lambda *_a, **_k: None)
        patch.setattr(intake_module, "check_submitted_paths", lambda *_a: None)
        patch.setattr(intake_module, "verify_single_branch", _passed)
        return Intake.submit(fake, payload)


@contextmanager
def _unreadable(kind: str, tail: str) -> Iterator[tuple[Path, Path]]:
    """A root and a path under it whose stat fails for a reason other than "not found"."""
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        if kind == "too_long":
            yield root, root / ("d" * 256 + tail)  # NAME_MAX is 255
        elif kind == "loop":
            (root / f"l{tail}").symlink_to(f"l{tail}")
            yield root, root / f"l{tail}"
        else:
            locked = root / "locked"
            (locked / f"d{tail}").mkdir(parents=True)
            locked.chmod(0)
            try:
                yield root, locked / f"d{tail}"
            finally:
                locked.chmod(0o700)


@given(st.sampled_from(["denied", "loop", "too_long"]), _TAILS)
@example("denied", "")  # the Issue's case: there, but not to be looked at
@example("loop", "\n::error::x")
@example("too_long", "")
def test_an_unreadable_dir_is_refused_with_its_reason(kind: str, tail: str) -> None:
    assume(kind != "denied" or os.geteuid() != 0)  # root looks through mode 0
    with _unreadable(kind, tail) as (root, path):
        with pytest.raises(OSError) as looked:
            os.stat(path)
        wanted = {"denied": errno.EACCES, "loop": errno.ELOOP, "too_long": errno.ENAMETOOLONG}
        assert looked.value.errno == wanted[kind]
        for site, (code, what) in _SITES.items():
            with pytest.raises(IntakeRefused) as refused:
                _call(site, root, path)
            assert refused.value.code == code, site
            assert refused.value.detail == (
                f"cannot look for the {what} {shown(str(path))}: {shown(looked.value.strerror)}"
            ), site


@given(st.sampled_from(["missing", "under_a_file", "a_file"]), _TAILS)
@example("missing", "")  # the other half: really not there
@example("under_a_file", "")
@example("a_file", "\n::error::x")
def test_an_absent_dir_still_says_it_does_not_exist(kind: str, tail: str) -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        (root / f"f{tail}").write_text("")
        paths = {
            "missing": root / f"m{tail}",
            "under_a_file": root / f"f{tail}" / "d",
            "a_file": root / f"f{tail}",
        }
        for site, (code, what) in _SITES.items():
            with pytest.raises(IntakeRefused) as refused:
                _call(site, root, paths[kind])
            assert refused.value.code == code, site
            expected = f"{what} {shown(str(paths[kind]))} does not exist"
            assert refused.value.detail == expected, site


@given(_TAILS)
@example("")  # positive control: the harness reaches past each check
def test_a_readable_dir_passes(tail: str) -> None:
    with tempfile.TemporaryDirectory() as raw:
        root = Path(raw)
        path = root / f"d{tail}"
        path.mkdir(mode=0o700)
        assert _call("in_flight", root, path) is not None
        assert _call("source", root, path) == path
        with pytest.raises(_Passed):
            _call("submit", root, path)

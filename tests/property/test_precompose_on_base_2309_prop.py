"""#2309: ``check_with_base`` tells a file the test commit changes in the base from one it adds
whatever the base repo's ``core.precomposeunicode`` says. With it true, git on macOS rewrites an
NFD ``<base>:<path>`` argument to NFC, so a changed NFD-named data file was read as added, and a
plugin symlink onto it (only changed files are matched through a plugin's file) was not refused."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Literal

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import base_fixture_names as bfn
from cairnwork.collected_names import CollectedRecord
from cairnwork.deferred_overlay import TestCommitRejected
from cairnwork.runtime_reach import CODE, resolve_record

# e-acute, n-tilde, o-diaeresis, A-ring and a Hangul syllable all have a second (NFD) spelling
_NAME = st.text(alphabet="ab\u00e9\u00f1\u00f6\u00c5\uac00", min_size=1, max_size=4)
_Form = Literal["NFC", "NFD"]
_FORMS: tuple[_Form, ...] = ("NFC", "NFD")
_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(repo: Path, *args: str, data: bytes = b"") -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], env=_ENV, check=True, capture_output=True, input=data
    )
    return done.stdout.decode().strip()


def _refusal(changed: str, linked: str, precompose: str) -> str | None:
    """The refusal code when the base holds ``changed`` and ``linked``, the test commit changes
    ``changed``, and the base run loads a plugin that is a symlink onto ``linked``."""
    with tempfile.TemporaryDirectory() as raw, tempfile.TemporaryDirectory() as out:
        repo, checkout = Path(raw), Path(out).resolve()
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")  # build with spellings as given
        blob = _git(repo, "hash-object", "-w", "--stdin", data=b"x = 1\n")
        for path in {changed, linked}:
            _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
            (checkout / path).parent.mkdir(parents=True, exist_ok=True)
            (checkout / path).write_bytes(b"x = 1\n")
        base = _git(repo, "commit-tree", _git(repo, "write-tree"), "-m", "base")
        _git(repo, "config", "core.precomposeunicode", precompose)
        plugin = checkout / "tests" / "plug.py"
        plugin.symlink_to(checkout / linked)
        record = CollectedRecord(frozenset(), (("plug", str(plugin)),), (), ())
        with pytest.MonkeyPatch.context() as patch:
            # the base run itself is stubbed (it needs a sandbox); its record is resolved for real
            patch.setattr(bfn, "collect", lambda *a: None)
            patch.setattr(
                bfn, "reach_record", lambda *a: ((resolve_record(record, checkout),), True)
            )
            task: Any = SimpleNamespace(
                repo=repo, base_commit=base, test_commit=base, test_roots=("tests",)
            )
            try:
                bfn.check_with_base(SimpleNamespace(account=None), task, (changed,), "run")
            except TestCommitRejected as exc:
                return exc.code
        return None


@given(
    folder=_NAME,
    form=st.sampled_from(_FORMS),
    precompose=st.sampled_from(["true", "false"]),
)
@example("p\u00e9", "NFD", "true")
@example("p\u00e9", "NFD", "false")
@example("p\u00e9", "NFC", "true")
def test_a_changed_base_file_is_read_as_changed_under_either_precompose_setting(
    folder: str, form: _Form, precompose: str
) -> None:
    changed = f"tests/{unicodedata.normalize(form, folder)}/data.txt"
    assert _refusal(changed, changed, precompose) == CODE
    assert _refusal(changed, "tests/other.txt", precompose) is None

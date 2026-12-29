"""#2306: ``check_roots_on_base`` sees the entry at a configured root whatever the base repo's
``core.precomposeunicode`` says (``git init`` on macOS writes true; on Linux it has no effect).
With it true, git on macOS rewrites a non-ASCII path argument to NFC, so a parent directory the
base tree spells NFD must not be named to git that way: a symlink or file below it is refused as
``TEST_ROOT_NOT_A_DIRECTORY`` under both settings, and a real directory is still accepted."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_tests as dt

# e-acute, n-tilde, o-diaeresis, A-ring and a Hangul syllable all have a second (NFD) spelling
_PART = st.text(alphabet="ab\u00e9\u00f1\u00f6\u00c5\uac00", min_size=1, max_size=4)
_SPELL = {
    "nfc": lambda p: unicodedata.normalize("NFC", p),
    "nfd": lambda p: unicodedata.normalize("NFD", p),
    "NFC": lambda p: unicodedata.normalize("NFC", p.upper()),
    "NFD": lambda p: unicodedata.normalize("NFD", p.upper()),
}
_SPELLS = st.lists(st.sampled_from(sorted(_SPELL)), min_size=3, max_size=3)
_ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_AUTHOR_NAME": "t",
    "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t",
    "GIT_COMMITTER_EMAIL": "t@example.invalid",
}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args], env=_ENV, check=True, capture_output=True, input=b""
    )
    return done.stdout.decode().strip()


def _refusal(entries: dict[str, str], root: str, precompose: str) -> str | None:
    """The refusal code for a real base commit holding ``entries`` (path -> mode), else None."""
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")  # build with spellings as given
        blob = _git(repo, "hash-object", "-w", "--stdin")
        for path, mode in entries.items():
            _git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")
        base = _git(repo, "commit-tree", _git(repo, "write-tree"), "-m", "base")
        listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", base)
        assert set(listed.split("\0")) - {""} == set(entries)  # the premise
        _git(repo, "config", "core.precomposeunicode", precompose)
        try:
            dt.check_roots_on_base(repo, base, (root,))
        except dt.TestCommitRejected as exc:
            return exc.code
        return None


@given(
    parts=st.lists(_PART, min_size=1, max_size=3),
    base_spells=_SPELLS,
    root_spells=_SPELLS,
    at=st.integers(min_value=0, max_value=2),
    mode=st.sampled_from(["120000", "100644"]),
    precompose=st.sampled_from(["true", "false"]),
)
# the Issue: a symlink under an NFD parent, the root spelled NFC or NFD, either setting
@example(["p\u00e9", "unit"], ["nfd"] * 3, ["nfc"] * 3, 1, "120000", "true")
@example(["p\u00e9", "unit"], ["nfd"] * 3, ["nfd"] * 3, 1, "120000", "true")
@example(["p\u00e9", "unit"], ["nfd"] * 3, ["nfc"] * 3, 1, "120000", "false")
@example(["p\u00e9", "unit"], ["nfd"] * 3, ["nfd"] * 3, 1, "120000", "false")
def test_the_entry_at_a_root_is_seen_under_either_precompose_setting(  # noqa: PLR0913
    parts: list[str],
    base_spells: list[str],
    root_spells: list[str],
    at: int,
    mode: str,
    precompose: str,
) -> None:
    there = [_SPELL[s](p) for s, p in zip(base_spells, parts, strict=False)]
    root = "/".join(_SPELL[s](p) for s, p in zip(root_spells, parts, strict=False))
    bad = "/".join(there[: at % len(parts) + 1])
    assert _refusal({bad: mode}, root, precompose) == "TEST_ROOT_NOT_A_DIRECTORY"
    assert _refusal({"/".join([*there, "test_a.py"]): "100644"}, root, precompose) is None

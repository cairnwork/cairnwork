"""#1940 (Refs #1714): ``check_roots_on_base`` finds a configured root part on the base whatever
its case and Unicode form (NFC or NFD, one name on APFS), at any depth and in either direction.
So a symlink or file spelled another way is refused as ``TEST_ROOT_NOT_A_DIRECTORY``, as are two
entries that differ only in Unicode form. A real directory spelled another way is accepted, and so
is an entry that only looks like the part (accents dropped, a fullwidth letter, a longer name).

The temporary repository sets ``core.precomposeunicode false``, so git takes each path as given."""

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


def _refusal(repo: Path, entries: dict[str, str], root: str) -> str | None:
    """The refusal code for a real base commit holding ``entries`` (path -> mode), else None."""
    blob = _git(repo, "hash-object", "-w", "--stdin")
    _git(repo, "read-tree", "--empty")
    for path, mode in entries.items():
        _git(repo, "update-index", "--add", "--cacheinfo", f"{mode},{blob},{path}")
    base = _git(repo, "commit-tree", _git(repo, "write-tree"), "-m", "base")
    listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", base)
    assert set(listed.split("\0")) - {""} == set(entries)  # the premise: spellings kept as given
    try:
        dt.check_roots_on_base(repo, base, ("zz", root))  # the second root is the one in question
    except dt.TestCommitRejected as exc:
        return exc.code
    return None


def _lookalikes(part: str) -> list[str]:
    """Other names that a looser comparison (accent or compatibility folding) could take."""
    bare = "".join(c for c in unicodedata.normalize("NFD", part) if not unicodedata.combining(c))
    wide = "".join(chr(ord(c) + 0xFEE0) if c in "ab" else c for c in part)
    bare = unicodedata.normalize("NFC", bare)
    return [name for name in (bare, wide, part + "a") if name != unicodedata.normalize("NFC", part)]


@given(
    parts=st.lists(_PART, min_size=1, max_size=3),
    base_spells=_SPELLS,
    root_spells=_SPELLS,
    at=st.integers(min_value=0, max_value=2),
    mode=st.sampled_from(["120000", "100644"]),
)
@example(["t\u00e9sts"], ["nfd"] * 3, ["nfc"] * 3, 0, "120000")  # the base spelled NFD
@example(["t\u00e9sts"], ["nfc"] * 3, ["nfd"] * 3, 0, "100644")  # the root spelled NFD
@example(["p\u00e9", "unit"], ["nfd"] * 3, ["nfc"] * 3, 1, "120000")  # under an NFD directory
def test_a_root_part_is_found_in_any_spelling_and_no_lookalike_is(
    parts: list[str], base_spells: list[str], root_spells: list[str], at: int, mode: str
) -> None:
    there = [_SPELL[s](p) for s, p in zip(base_spells, parts, strict=False)]
    root = "/".join(_SPELL[s](p) for s, p in zip(root_spells, parts, strict=False))
    i = at % len(parts)  # the part that is not a directory; those above it are
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")
        bad = "/".join(there[: i + 1])
        assert _refusal(repo, {bad: mode}, root) == "TEST_ROOT_NOT_A_DIRECTORY"
        assert _refusal(repo, {"/".join([*there, "test_a.py"]): "100644"}, root) is None
        for other in _lookalikes(parts[i]):
            apart = "/".join([*there[:i], other])
            assert _refusal(repo, {apart: mode}, root) is None, apart


@given(part=_PART.filter(lambda p: _SPELL["nfc"](p) != _SPELL["nfd"](p)), spell=_SPELLS)
@example("t\u00e9sts", ["nfc"] * 3)
def test_two_directories_differing_only_in_unicode_form_are_refused(
    part: str, spell: list[str]
) -> None:
    twins = {f"{_SPELL[form](part)}/test_a.py": "100644" for form in ("nfc", "nfd")}
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")
        assert _refusal(repo, twins, _SPELL[spell[0]](part)) == "TEST_ROOT_NOT_A_DIRECTORY"

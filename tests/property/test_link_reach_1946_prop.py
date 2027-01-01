"""#1946 (Refs #1714): a tracked link at, above or under a test root is listed by ``base_tree``
whatever the case and Unicode form (NFC or NFD, one name on APFS) of each part of the link's path
and of the root; the link keeps its own spelling. A link with a part that only looks like the
root's part (accents dropped, a fullwidth letter, a longer name) is not listed."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import p2p_links

# e-acute, n-tilde, o-diaeresis, A-ring and a Hangul syllable all have a second (NFD) spelling
_PART = st.text(alphabet="ab\u00e9\u00f1\u00f6\u00c5\uac00", min_size=1, max_size=4)
_SPELL = {
    "nfc": lambda p: unicodedata.normalize("NFC", p),
    "nfd": lambda p: unicodedata.normalize("NFD", p),
    "NFC": lambda p: unicodedata.normalize("NFC", p.upper()),
    "NFD": lambda p: unicodedata.normalize("NFD", p.upper()),
}
_SPELLS = st.lists(st.sampled_from(sorted(_SPELL)), min_size=4, max_size=4)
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


def _links(repo: Path, link: str, roots: tuple[str, ...]) -> list[str]:
    """What ``base_tree`` lists for a real commit holding one symlink entry named ``link``."""
    blob = _git(repo, "hash-object", "-w", "--stdin")
    _git(repo, "read-tree", "--empty")
    _git(repo, "update-index", "--add", "--cacheinfo", f"120000,{blob},{link}")
    commit = _git(repo, "commit-tree", _git(repo, "write-tree"), "-m", "base")
    task = SimpleNamespace(repo=repo, base_commit=commit, test_roots=roots)
    names, links = p2p_links.base_tree(task)
    assert names == link.encode()  # the premise: git kept the spelling as given
    return links


def _lookalike(part: str) -> list[str]:
    """Other names that a looser comparison (accent or compatibility folding) could take."""
    bare = "".join(c for c in unicodedata.normalize("NFD", part) if not unicodedata.combining(c))
    wide = "".join(chr(ord(c) + 0xFEE0) if c in "ab" else c for c in part)
    bare = unicodedata.normalize("NFC", bare)
    return [name for name in (bare, wide, part + "a") if name != unicodedata.normalize("NFC", part)]


@given(
    root=st.lists(_PART, min_size=1, max_size=3),
    where=st.sampled_from(["at", "above", "under"]),
    link_spells=_SPELLS,
    root_spells=_SPELLS,
    at=st.integers(min_value=0, max_value=3),
)
@example(["t\u00e9sts"], "at", ["nfd"] * 4, ["nfc"] * 4, 0)
@example(["t\u00e9sts"], "under", ["nfd"] * 4, ["nfc"] * 4, 0)
@example(["p\u00e9", "unit"], "above", ["nfd"] * 4, ["nfc"] * 4, 0)
@example(["p\u00e9", "unit"], "under", ["nfc"] * 4, ["nfd"] * 4, 1)  # the root spelled NFD
@example(["\u00f1", "\u00e9"], "at", ["NFD", "nfc"] * 2, ["nfc", "NFD"] * 2, 1)
def test_a_link_reaches_its_root_in_any_spelling_and_no_lookalike_does(
    root: list[str], where: str, link_spells: list[str], root_spells: list[str], at: int
) -> None:
    parts = {"at": root, "above": root[:-1] or root, "under": [*root, "below"]}[where]
    link = [_SPELL[s](p) for s, p in zip(link_spells, parts, strict=False)]
    spelled = "/".join(_SPELL[s](p) for s, p in zip(root_spells, root, strict=False))
    roots = ("zz", spelled)  # the second root is the one in question
    i = at % min(len(parts), len(root))  # a part that is compared with the root's
    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")
        path = "/".join(link)
        assert _links(repo, path, roots) == [path]
        for other in _lookalike(parts[i]):
            apart = "/".join([*link[:i], other, *link[i + 1 :]])
            assert _links(repo, apart, roots) == [], apart

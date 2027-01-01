"""#2309: ``overlay_tree`` removes every file the test commit deletes, whatever the base repo's
``core.precomposeunicode`` says (``git init`` on macOS writes true; on Linux it has no effect).
With it true, git on macOS rewrites an NFD path argument to NFC, so ``update-index
--force-remove`` of an NFD-spelled entry removes nothing and the judged tree keeps the file. Laid
over its own parent, a test commit must give exactly its own tree."""

from __future__ import annotations

import os
import subprocess
import tempfile
import unicodedata
from pathlib import Path
from typing import Literal

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_tests as dt
from cairnwork.deferred_overlay import overlay_tree

# e-acute, n-tilde, o-diaeresis, A-ring and a Hangul syllable all have a second (NFD) spelling
_NAME = st.text(alphabet="ab\u00e9\u00f1\u00f6\u00c5\uac00", min_size=1, max_size=4)
_Form = Literal["NFC", "NFD"]
_FORMS: tuple[_Form, ...] = ("NFC", "NFD")
_FILE = st.tuples(_NAME, st.sampled_from(_FORMS))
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


def _commit(repo: Path, entries: dict[str, bytes], *parents: str) -> str:
    """A commit holding exactly ``entries`` (path -> content), spelled as given."""
    _git(repo, "read-tree", "--empty")
    for path, data in entries.items():
        blob = _git(repo, "hash-object", "-w", "--stdin", data=data)
        _git(repo, "update-index", "--add", "--cacheinfo", f"100644,{blob},{path}")
    links = [arg for parent in parents for arg in ("-p", parent)]
    return _git(repo, "commit-tree", _git(repo, "write-tree"), *links, "-m", "c")


def _one_name(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


@given(
    files=st.lists(_FILE, min_size=1, max_size=3, unique_by=lambda f: _one_name(f[0])),
    precompose=st.sampled_from(["true", "false"]),
)
@example([("p\u00e9", "NFD")], "true")
@example([("p\u00e9", "NFD")], "false")
@example([("p\u00e9", "NFC")], "true")
def test_a_deleted_file_leaves_the_judged_tree_under_either_precompose_setting(
    files: list[tuple[str, _Form]], precompose: str
) -> None:
    gone = {f"tests/data/{unicodedata.normalize(form, name)}.txt" for name, form in files}
    with tempfile.TemporaryDirectory() as raw, tempfile.TemporaryDirectory() as scratch:
        repo = Path(raw)
        _git(repo, "init", "-q")
        _git(repo, "config", "core.precomposeunicode", "false")  # build with spellings as given
        kept = {"tests/test_a.py": b"x = 1\n"}
        base = _commit(repo, {**kept, **dict.fromkeys(gone, b"old\n")})
        listed = _git(repo, "ls-tree", "-r", "-z", "--name-only", base)
        assert set(listed.split("\0")) - {""} == {*kept, *gone}  # the premise
        test_commit = _commit(repo, {"tests/test_a.py": b"x = 2\n"}, base)
        _git(repo, "config", "core.precomposeunicode", precompose)
        paths, deleted = dt.test_paths(repo, base, test_commit)
        assert set(deleted) == gone
        judged = overlay_tree(repo, base, test_commit, paths, Path(scratch) / "index", deleted)
        assert judged == _git(repo, "rev-parse", f"{test_commit}^{{tree}}")

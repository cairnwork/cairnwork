"""INV-B19..B21: treecompare.tree_differences against a real git repository (offline, tmp dirs).

Implicit rule: "the clone holds exactly its candidate commit" is decided by this one function, so it
must be complete (a materialised commit has no difference) and sound (any single edit to the tree,
in content, mode, presence or type, is reported), and its answer is sorted.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from _invb_common import pick
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.treecompare import tree_differences

_NAME = st.sampled_from(["a", "b", "c"])
_PATHS = st.lists(
    st.one_of(
        _NAME.map(lambda n: f"f{n}.txt"),
        st.tuples(_NAME, _NAME).map(lambda t: f"d{t[0]}/{t[1]}.txt"),
    ),
    min_size=1,
    max_size=4,
    unique=True,
)  # file names start with f, directories with d: a path is never both a file and a directory
_BODY = st.binary(max_size=40)


def _git(cwd: Path, *args: str) -> str:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    out = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false", *args],
        cwd=cwd,
        capture_output=True,
        check=True,
        env=env,
        timeout=60,
    )
    return out.stdout.decode().strip()


def _build(files: dict[str, bytes], modes: set[str]):
    root = Path(tempfile.mkdtemp(prefix="invb-tc-")).resolve()
    repo, clone = root / "repo", root / "clone"
    repo.mkdir()
    clone.mkdir()
    _git(repo, "init", "-q")
    for rel, data in files.items():
        for base in (repo, clone):
            (base / rel).parent.mkdir(parents=True, exist_ok=True)
            (base / rel).write_bytes(data)
            if rel in modes:
                (base / rel).chmod(0o755)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return root, repo, clone, _git(repo, "rev-parse", "HEAD")


@st.composite
def _trees(draw):
    paths = draw(_PATHS)
    return {p: draw(_BODY) for p in paths}, {p for p in paths if draw(st.booleans())}


@pick("invb_slow")
@given(_trees())
def test_invb19_a_materialised_commit_has_no_difference(tree):
    files, modes = tree
    root, repo, clone, commit = _build(files, modes)
    try:
        assert tree_differences(repo, commit, clone) == []
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pick("invb_slow")
@given(_trees(), st.data())
def test_invb20_any_single_edit_is_reported_and_the_answer_is_sorted(tree, data):
    files, modes = tree
    root, repo, clone, commit = _build(files, modes)
    try:
        victim = data.draw(st.sampled_from(sorted(files)))
        target = clone / victim
        edit = data.draw(
            st.sampled_from(["content", "delete", "extra", "chmod", "symlink", "extra_dir"])
        )
        if edit == "content":
            target.write_bytes(files[victim] + b"x")
        elif edit == "delete":
            target.unlink()
        elif edit == "extra":
            (clone / "zz_extra.txt").write_bytes(b"")
        elif edit == "chmod":
            target.chmod(0o644 if victim in modes else 0o755)
        elif edit == "symlink":
            target.unlink()
            target.symlink_to("elsewhere")
        else:
            (clone / "zz_dir").mkdir()
        diffs = tree_differences(repo, commit, clone)
        assert diffs, f"edit {edit!r} on {victim!r} was not reported"
        assert diffs == sorted(diffs)
    finally:
        shutil.rmtree(root, ignore_errors=True)


@pick("invb_slow")
@given(_trees())
def test_invb21_only_the_top_level_dot_git_of_the_clone_is_ignored(tree):
    files, modes = tree
    root, repo, clone, commit = _build(files, modes)
    try:
        (clone / ".git").mkdir()
        (clone / ".git" / "config").write_text("x")
        assert tree_differences(repo, commit, clone) == []
        nested_dirs = sorted({p.split("/")[0] for p in files if "/" in p})
        if nested_dirs:
            (clone / nested_dirs[0] / ".git").mkdir()
            assert tree_differences(repo, commit, clone) != []
    finally:
        shutil.rmtree(root, ignore_errors=True)

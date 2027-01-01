"""Verifier rootdir/confcutdir and private ini isolate the tree from ancestor setup (#2000)."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import pytest
from test_candidate_narrow_1941 import TEST_N as TEST
from test_candidate_narrow_1941 import _git, _write

NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
FIXED = NORM.replace("if p.startswith", "while p.startswith")
SUBPROCESS = "import subprocess\n\n"


ANCESTOR_FILES = (
    "pytest.ini",
    ".pytest.ini",
    "pytest.toml",
    ".pytest.toml",
    "pyproject.toml",
    "setup.cfg",
    "tox.ini",
    "tox.toml",
    "conftest.py",
    "noxfile.py",
    "sitecustomize.py",
    "usercustomize.py",
    "fixture.pth",
)
ATTACK_SHAPES = (
    ("tox.toml", "[tool.tox.env_run_base]\nset_env = ['PYTEST_ADDOPTS=-q']\n"),
    ("tox.ini", "[testenv]\nsetenv = PYTEST_ADDOPTS=-q\n"),
)


@pytest.mark.parametrize("distance", [1, 2], ids=["parent", "grandparent"])
@pytest.mark.parametrize("name", ANCESTOR_FILES)
def test_ancestor_files_outside_verifier_read_surface_keep_quiet_tree(
    tmp_path: Path, distance: int, name: str
) -> None:
    """Only the ancestor file named by `name` differs; rootdir/confcutdir keep pytest inside."""
    repo = _repo_path(tmp_path, distance)
    _assert_accepted_at(repo, distance, (name, ""))


@pytest.mark.parametrize("distance", [1, 2], ids=["parent", "grandparent"])
@pytest.mark.parametrize("path,content", ATTACK_SHAPES)
def test_ancestor_tox_files_outside_verifier_read_surface_keep_quiet_tree(
    tmp_path: Path, distance: int, path: str, content: str
) -> None:
    """Only the ancestor tox.ini or tox.toml named by `path` differs."""
    repo = _repo_path(tmp_path, distance)
    _assert_accepted_at(repo, distance, (path, content))


@pytest.mark.parametrize("distance", [1, 2], ids=["parent", "grandparent"])
def test_ancestor_conftest_is_outside_confcutdir(tmp_path: Path, distance: int) -> None:
    repo = _repo_path(tmp_path, distance)
    _assert_accepted_at(repo, distance, ("conftest.py", "pytest_plugins = ['evil']\n"))


def test_no_ancestor_pytest_setup_keeps_quiet_tree(tmp_path: Path) -> None:
    repo = _repo_path(tmp_path, 1)
    try:
        assert _tree_verdict_at(repo, None) == "ACCEPTED"
    finally:
        shutil.rmtree(repo.parents[2], ignore_errors=True)


@pytest.mark.parametrize("distance", [1, 2], ids=["parent", "grandparent"])
def test_unrelated_ancestor_file_keeps_quiet_tree(tmp_path: Path, distance: int) -> None:
    repo = _repo_path(tmp_path, distance)
    ancestor = repo.parents[distance - 1]
    ancestor.mkdir(parents=True, exist_ok=True)
    (ancestor / "README.md").write_text("ordinary documentation\n")
    try:
        assert _tree_verdict_at(repo, None) == "ACCEPTED"
    finally:
        shutil.rmtree(repo.parents[2], ignore_errors=True)


def _repo_path(tmp_path: Path, distance: int) -> Path:
    # macOS's pytest temp root can itself have config; use a unique root under /private/tmp.
    # xdist workers can share tmp_path.name, so mkdtemp keeps each caller's root private.
    if Path("/private/tmp").is_dir():
        root = Path(tempfile.mkdtemp(dir="/private/tmp"))
    else:
        root = tmp_path
    return root / "one" / "two" / "repo"


def _assert_accepted_at(repo: Path, distance: int, ancestor_file: tuple[str, str]) -> None:
    """The only extra file is above rootdir; private -c and confcutdir prevent pytest reading it."""
    ancestor = repo.parents[distance - 1]
    target = ancestor / ancestor_file[0]
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(ancestor_file[1])
    try:
        assert _tree_verdict_at(repo, None) == "ACCEPTED"
    finally:
        shutil.rmtree(repo.parents[2], ignore_errors=True)


def _tree_verdict_at(repo: Path, _: tuple[str, str] | None) -> str:
    repo.mkdir(parents=True, exist_ok=True)
    _git(repo, "init", "-q")
    _write(
        repo,
        {
            "pkg/__init__.py": "",
            "pkg/util.py": SUBPROCESS + NORM,
            "vendor/util.py": "def norm(p):\n    return p\n",
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"pkg/util.py": SUBPROCESS + FIXED})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"tests/test_n.py": TEST})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    tests = _git(repo, "rev-parse", "HEAD")
    from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
    from cairnwork.workspace import CandidateRejected

    try:
        refuse_new_sys_path_mutation(repo, base_sha, candidate, ["pkg/util.py"], tests)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"

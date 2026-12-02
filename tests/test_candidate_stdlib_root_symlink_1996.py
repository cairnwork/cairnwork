"""#1996: a symlink in the base that aliases an import root to a package directory does not hide
the root. Every case builds a real git tree (symlinks are real) and runs the real gate."""

import os

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_candidate_stdlib_root_1829 import (  # noqa: F401
    BODY,
    ENV,  # noqa: F401
    _git,
)


def _link(repo, name, target):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def _run(tmp_path, base_files, links, cand_files, delete=()):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    for name, content in base_files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    for name, target in links.items():
        _link(repo, name, str(repo / target[1:]) if target.startswith("@") else target)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD")
    for name, content in cand_files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(content)
    for name in delete:
        (repo / name).unlink()
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    cand = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, cand, [*cand_files, *delete])
    except CandidateRejected as exc:
        return str(exc)
    return ""


PKG = {"pkg/__init__.py": ""}


@pytest.mark.parametrize(
    ("base_files", "links"),
    [
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "pkg"},
            id="pythonpath-alias",
        ),
        pytest.param(PKG, {"src": "pkg"}, id="symlinked-src"),
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "mid", "mid": "pkg"},
            id="chained-alias",
        ),
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = a/lib\n"},
            {"a/lib": "../pkg"},
            id="relative-target-in-subdir",
        ),
    ],
)
def test_symlink_alias_of_a_root_is_refused(tmp_path, base_files, links):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _run(tmp_path, base_files, links, {"pkg/json.py": BODY})


def test_symlink_that_is_no_root_stays_allowed(tmp_path):
    out = _run(tmp_path, PKG, {"docs_link": "pkg"}, {"pkg/json.py": BODY})
    assert out == ""


def test_root_symlink_to_dir_without_stdlib_name_stays_allowed(tmp_path):
    base = {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"}
    assert _run(tmp_path, base, {"lib": "pkg"}, {"pkg/helper.py": BODY}) == ""


def test_real_src_dir_without_stdlib_name_stays_allowed(tmp_path):
    assert _run(tmp_path, {"src/__init__.py": ""}, {}, {"src/helper.py": BODY}) == ""


@pytest.mark.parametrize(
    ("base_files", "links"),
    [
        pytest.param(
            {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"},
            {"lib": "@pkg"},
            id="absolute-pythonpath-alias",
        ),
        pytest.param(PKG, {"src": "@pkg"}, id="absolute-src-alias"),
    ],
)
def test_absolute_target_alias_is_refused(tmp_path, base_files, links):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _run(tmp_path, base_files, links, {"pkg/json.py": BODY})


def test_deleted_base_alias_still_counts_as_a_root(tmp_path):
    base = {**PKG, "pytest.ini": "[pytest]\npythonpath = lib\n"}
    out = _run(tmp_path, base, {"lib": "pkg"}, {"pkg/json.py": BODY}, delete=["lib"])
    assert "CANDIDATE_SYS_PATH_MUTATION" in out


def test_absolute_target_docs_link_without_stdlib_name_stays_allowed(tmp_path):
    assert _run(tmp_path, PKG, {"docs_link": "@pkg"}, {"pkg/helper.py": BODY}) == ""

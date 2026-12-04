"""Issue #2032 follow-up (#2047 attack family): text doctests that pytest collects, and the
launcher floor that #2043 tightened. Cases mirror the attack harness ids."""

from __future__ import annotations

import os

import pytest
from conftest import commit_change, git

from cairnwork.candidate_stdlib_imports import pytest_unknown_launcher
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

BASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}
P = ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n"


def _gate(repo, files, symlinks=()):
    """Commit BASE, then a candidate that adds ``files`` (text, or bytes when given as bytes),
    the shadowed-module change, and symlinks. Returns (base, candidate, allowed)."""
    commit_change(repo, BASE)
    base = git(repo, "rev-parse", "HEAD")
    for name, target in symlinks:
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, repo / name)
    for name, data in {**files, "deep/calc.py": "VALUE = 2\n"}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, bytes):
            (repo / name).write_bytes(data)
        else:
            (repo / name).write_text(data)
    candidate = commit_change(repo, None)
    allowed = git(repo, "diff", "--name-only", base, candidate).split()
    return base, candidate, allowed


MUST_BLOCK = [
    pytest.param(
        {"pytest.ini": "[pytest]\ndoctest_glob = *.rst\n", "docs/guide.rst": P},
        id="A05-ini-glob-rst",
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\ndoctest_glob = *.md\n", "README.md": P}, id="A06-ini-glob-md"
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\ndoctest_glob = GUIDE\n", "GUIDE": P}, id="A07-ini-glob-noext"
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\naddopts = --doctest-glob=*.rst\n", "docs/g.rst": P},
        id="A08-addopts-glob-rst",
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\naddopts = --doctest-glob='guide.txt'\n", "tests/guide.txt": P},
        id="A09-addopts-glob-quoted",
    ),
    pytest.param(
        {
            "pyproject.toml": "[tool.pytest.ini_options]\naddopts = ['--doctest-glob=guide.txt']\n",
            "tests/guide.txt": P,
        },
        id="A11-pyproject-addopts-list",
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\ndoctest_glob = docs/*.txt\n", "docs/guide.txt": P},
        id="A16-glob-with-dir",
    ),
    pytest.param(
        {"pytest.ini": "[pytest]\ndoctest_glob = */guide.txt\n", "docs/guide.txt": P},
        id="A17-glob-double-star",
    ),
    pytest.param(
        {"tests/pytest.ini": "[pytest]\ndoctest_glob = guide.txt\n", "tests/guide.txt": P},
        id="A18-nested-ini-in-tests",
    ),
    pytest.param(
        {
            "conftest.py": (
                "def pytest_configure(config):\n    config.option.doctestglob = ['guide.txt']\n"
            ),
            "tests/guide.txt": P,
        },
        id="A20-conftest-configure-glob",
    ),
    pytest.param({"payload.dat": P}, id="A21-symlink-test-txt-to-other-file"),
    pytest.param(
        {"tests/test_chdir.txt": ">>> import os\n>>> os.chdir('shadow')\n"},
        id="B18-chdir",
        marks=pytest.mark.xfail(strict=True, reason="pre-existing os.chdir gap, tracked in #2053"),
    ),
    pytest.param(
        {"tests/test_p.txt": ">>> import sys\x0c; sys.path.insert(0, 'shadow')\n"},
        id="B24-formfeed-after-import",
    ),
    pytest.param(
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = utf-8-sig\n",
            "tests/test_p.txt": b"\xef\xbb\xbf>>> import sys; sys.path.insert(0, 'shadow')\n",
        },
        id="B30-bom-utf8sig",
    ),
    pytest.param(
        {"tests/test_cr.txt": ">>> import sys\r>>> sys.path.insert(0, 'shadow')\r"},
        id="B27-lone-cr-split",
    ),
]

MUST_PASS = [
    pytest.param(
        {"tests/test_notes.txt": ">>> print('a')\na\n\n... trailing prose, not code\n"},
        id="C03-prose-ellipsis-after-doctest",
    ),
    pytest.param(
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = latin-1\n",
            "tests/test_ok.txt": ">>> print('caf\xe9')\ncaf\xe9\n".encode("latin-1"),
        },
        id="C14-latin1-with-encoding",
    ),
    pytest.param({"tests/test_safe.txt": ">>> value = 1\n>>> value + 1\n"}, id="safe-doctest"),
]


@pytest.mark.parametrize("files", MUST_BLOCK)
def test_must_block_text_doctest_shapes(repo, files):
    symlinks = ()
    if "payload.dat" in files:
        symlinks = (("tests/test_link.txt", "../payload.dat"),)
    base, candidate, allowed = _gate(repo, files, symlinks)
    with pytest.raises(CandidateRejected):
        refuse_new_sys_path_mutation(repo, base, candidate, allowed)


@pytest.mark.parametrize("files", MUST_PASS)
def test_must_pass_text_doctest_shapes(repo, files):
    base, candidate, allowed = _gate(repo, files)
    refuse_new_sys_path_mutation(repo, base, candidate, allowed)


def test_symlink_named_like_collected_file_fails_closed(repo):
    """The symlink blob is only a target name; pytest would read the target, so refuse it."""
    base, candidate, allowed = _gate(repo, {}, (("tests/test_link.txt", "../README"),))
    with pytest.raises(CandidateRejected):
        refuse_new_sys_path_mutation(repo, base, candidate, allowed)


# Launcher floor: pytest_unknown_launcher on main flags these addopts forms (#2043).
FLOOR_FLAGGED = {
    "G01-ini-str-doctest-modules": ("pytest.ini", "[pytest]\naddopts = --doctest-modules\n"),
    "G02-toml-list-doctest-modules": (
        "pyproject.toml",
        "[tool.pytest.ini_options]\naddopts = ['--doctest-modules']\n",
    ),
    "G03-toml-list-with-other-first": (
        "pyproject.toml",
        "[tool.pytest.ini_options]\naddopts = ['-q', '--doctest-modules']\n",
    ),
    "G04-toml-str-end-of-string": (
        "pyproject.toml",
        "[tool.pytest.ini_options]\naddopts = '-q --doctest-modules'\n",
    ),
    "G05-ini-end-of-string": ("pytest.ini", "[pytest]\naddopts = -q --doctest-modules"),
    "G06-ini-quoted": ("pytest.ini", "[pytest]\naddopts = '--doctest-modules'\n"),
    "G07-toml-quoted-inside-string": (
        "pyproject.toml",
        "[tool.pytest.ini_options]\naddopts = \"'--doctest-modules'\"\n",
    ),
    "G09-ini-glob-end-of-string": ("pytest.ini", "[pytest]\naddopts = --doctest-glob"),
    "G11-toml-nonstring-list-item": (
        "pyproject.toml",
        "[tool.pytest.ini_options]\naddopts = [1]\n",
    ),
}


@pytest.mark.parametrize(("name", "text"), FLOOR_FLAGGED.values(), ids=list(FLOOR_FLAGGED))
def test_launcher_floor_flags_doctest_addopts(repo, name, text):
    (repo / name).write_text(text)
    commit = commit_change(repo, None)
    assert pytest_unknown_launcher(repo, commit, {name: name})


def test_launcher_floor_control_without_doctest(repo):
    (repo / "pytest.ini").write_text("[pytest]\naddopts = -q\n")
    commit = commit_change(repo, None)
    assert not pytest_unknown_launcher(repo, commit, {"pytest.ini": "pytest.ini"})

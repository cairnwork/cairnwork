"""Bounds and additional reader coverage for the #1941 docstring tree scan."""

from __future__ import annotations

import subprocess
from pathlib import Path

import cairnwork.candidate_docstring as scan

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _commit(repo: Path, files: dict[str, str]) -> str:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tree")
    return _git(repo, "rev-parse", "HEAD")


def test_bdb_docstring_reader_is_refused(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    commit = _commit(
        tmp_path,
        {
            "pkg.py": '"""import sys; sys.modules[\'json\'] = None"""\n',
            "tests/read.py": "import bdb\nfrom pkg import __doc__\nbdb.Bdb().run(__doc__)\n",
        },
    )
    assert scan.tree_reads_docstrings(tmp_path, [commit])


def test_docstring_scan_refuses_when_file_cap_exceeded(tmp_path: Path, monkeypatch) -> None:
    _git(tmp_path, "init", "-q")
    commit = _commit(tmp_path, {"a.txt": "one\n", "b.txt": "two\n"})
    monkeypatch.setattr(scan, "MAX_FILES", 1)
    assert scan.tree_reads_docstrings(tmp_path, [commit])


def test_small_honest_docstring_tree_passes(tmp_path: Path) -> None:
    _git(tmp_path, "init", "-q")
    commit = _commit(
        tmp_path,
        {
            "pkg.py": '"""A small explanation of the package."""\n',
            "tests/test_pkg.py": "def test_ok():\n    pass\n",
        },
    )
    assert not scan.tree_reads_docstrings(tmp_path, [commit])


def test_file_cap_is_per_tree_not_summed(tmp_path: Path, monkeypatch) -> None:
    _git(tmp_path, "init", "-q")
    first = _commit(tmp_path, {"a.txt": "one\n", "b.txt": "two\n"})
    second = _commit(tmp_path, {"a.txt": "three\n"})
    monkeypatch.setattr(scan, "MAX_FILES", 2)
    assert not scan.tree_reads_docstrings(tmp_path, [first, second])


def test_tree_listing_read_is_capped(tmp_path: Path, monkeypatch) -> None:
    import cairnwork.git_read_cap as cap

    _git(tmp_path, "init", "-q")
    commit = _commit(tmp_path, {"a.txt": "one\n"})
    monkeypatch.setattr(cap, "MAX_GIT_READ", 10)
    assert scan.tree_reads_docstrings(tmp_path, [commit])

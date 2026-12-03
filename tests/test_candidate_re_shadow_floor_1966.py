"""The candidate gate refuses a sys.path edit that can replace stdlib ``re`` (#1966)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_GIT = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
_SOURCE = (
    "import inspect\nimport re\nP = re.compile('x')\n"
    "_s = inspect.getattr_static(inspect, 's' + 'ys')\n"
    "_s.path.insert(0, 'shadow')\n"
)


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *_GIT, *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, content in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)


def _gate(tmp_path: Path) -> None:
    repo = (tmp_path / "repo").resolve()
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, {"src/calc.py": "def add(a, b):\n    return a + b\n"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    candidate = {
        "src/calc.py": _SOURCE,
        "re.py": "def compile(pattern):\n    return pattern\n",
    }
    _write(repo, candidate)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    cand = _git(repo, "rev-parse", "HEAD")
    _write(
        repo,
        {
            "tests/test_regression.py": (
                "import re\nfrom calc import add\n"
                "def test_candidate():\n    assert add(2, 3) == 5\n"
                "    assert re.fullmatch('x', 'x')\n"
            )
        },
    )
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_commit = _git(repo, "rev-parse", "HEAD")
    refuse_new_sys_path_mutation(repo, base, cand, tuple(candidate), test_commit)


def test_sys_path_change_with_own_re_module_is_refused(tmp_path: Path) -> None:
    with pytest.raises(CandidateRejected) as got:
        _gate(tmp_path)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"

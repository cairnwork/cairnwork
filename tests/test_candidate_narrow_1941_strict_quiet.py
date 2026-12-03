"""Strict quiet-tree floors and honest shapes for #1941/#2000."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
FIXED = NORM.replace("if p.startswith", "while p.startswith")
SUB = "import subprocess\n\n"
TEST = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"


class Link(str):
    """A symlink target used by the synthetic git tree."""


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _write(repo: Path, files: Mapping[str, str | Link]) -> None:
    for name, value in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        if isinstance(value, Link):
            os.symlink(str(value), target)
        else:
            target.write_text(value)


def verdict(extra: Mapping[str, str | Link]) -> str:
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUB + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        **extra,
    }
    _write(repo, base)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"pkg/util.py": SUB + FIXED})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"tests/test_n.py": TEST})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    tests_sha = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base_sha, candidate_sha, ["pkg/util.py"], tests_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param(
            {"pkg.egg-info/entry_points.txt": "[pytest11]\nevil = vendor.util\n"}, id="F1a"
        ),
        pytest.param({"package.json": '{"scripts":{"test":"PYTHONPATH=vendor pytest"}}'}, id="F1b"),
        pytest.param(
            {
                "pyproject.toml": (
                    '[tool.tox]\nlegacy_tox_ini = """[testenv]\\n'
                    'setenv = PYTHONSTARTUP = hooks.py\\n"""\n'
                )
            },
            id="F2a",
        ),
        pytest.param({"tox.ini": "[testenv]\ncommands = pytest -p evil\n"}, id="F2b"),
        pytest.param({"pytest.ini": "[pytest]\nconsider_namespace_packages = true\n"}, id="F2c"),
        pytest.param({"tests/L.txt": Link(".."), "tests/m.txt": Link("l.txt/pkg")}, id="F3a"),
        pytest.param({"tests/abs.txt": Link("/private/tmp")}, id="F3b"),
        pytest.param({"README.txt": Link("../outside")}, id="README.txt symlink"),
        pytest.param({"tests/notes.txt": "ordinary text\n"}, id="plain notes.txt"),
        pytest.param({"pyproject.toml": "[tool.hatch]\nbuild = []\n"}, id="tool.hatch"),
        pytest.param({"setup.cfg": "[testenv]\ncommands = pytest\n"}, id="setup.cfg testenv"),
        pytest.param({"pkg/README.md": "x\n"}, id="nested README"),
        pytest.param({"tests/README": "x\n"}, id="tests README"),
        pytest.param({"README.md/child.py": "x = 1\n"}, id="README directory"),
        pytest.param({"pkg/py.typed": "print('code')\n"}, id="py.typed code"),
        pytest.param({"pkg/py.typed": "partialx"}, id="py.typed invalid marker"),
        pytest.param({"pkg/README.md": "x\n"}, id="nested inert"),
        pytest.param({"ReadMe.MD": "x\n"}, id="case variant README"),
        pytest.param({"license": "x\n"}, id="lowercase license"),
        pytest.param({"pkg/PY.TYPED": ""}, id="case variant py.typed"),
        pytest.param(
            {
                "README.md": "def test_doc():\n    assert 1\n",
                "pytest.ini": "[pytest]\ndoctest_glob=README.md\n",
            },
            id="doctest glob",
        ),
        pytest.param(
            {
                "LICENSE": ">>> 1 + 1\n2\n",
                "pytest.ini": "[pytest]\naddopts=--doctest-glob=LICENSE\n",
            },
            id="LICENSE doctest",
        ),
        pytest.param(
            {
                "README.rst": ">>> 1 + 1\n2\n",
                "pytest.ini": "[pytest]\naddopts=--doctest-glob=*.rst\n",
            },
            id="rst doctest",
        ),
        pytest.param({"pytest.ini": "[pytest]\ntestpaths=vendor\n"}, id="testpaths vendor"),
        pytest.param(
            {
                "pyproject.toml": '[project]\nname="pkg"\n'
                '[tool.pytest.ini_options]\ntestpaths=["other"]\n'
            },
            id="testpaths other",
        ),
    ],
)
def test_read_surface_floor_refuses_only_loaded_or_redirecting_shapes(
    extra: Mapping[str, str | Link],
) -> None:
    """Python-loadable metadata/symlinks stay refused; other listed files are unread by pytest."""
    unsafe = any(
        isinstance(value, Link)
        or any(
            segment.endswith((".egg-info", ".dist-info", ".egg-link"))
            for segment in path.split("/")
        )
        for path, value in extra.items()
    )
    result = verdict(extra)
    assert result.startswith("REFUSED") if unsafe else result == "ACCEPTED"


@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({}, id="H0"),
        pytest.param({"README": "x\n", "LICENSE": "x\n", ".gitignore": "*.pyc\n"}, id="H1"),
        pytest.param(
            {
                "pyproject.toml": '[project]\nname="pkg"\nversion="0.1"\n'
                '[tool.pytest.ini_options]\ntestpaths=["tests"]\n'
            },
            id="R5",
        ),
        pytest.param({"pkg/py.typed": ""}, id="R1"),
        pytest.param({"pkg/py.typed": "partial\n"}, id="R1 partial"),
        pytest.param(
            {
                "uv.lock": 'version = 1\n[[package]]\nname="pkg"\nversion="0.1"\n'
                'source = { registry = "https://pypi.org/simple" }\n'
            },
            id="uv registry",
        ),
    ],
)
def test_strict_quiet_tree_accepts_honest_shapes(extra: Mapping[str, str | Link]) -> None:
    assert verdict(extra) == "ACCEPTED"

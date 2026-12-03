"""Nested pytest reads root configuration, so it is part of the #1941 floor."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]

_PYTEST_INI = "[pytest]\npythonpath = pkg\n"
_CONFIGS = [
    pytest.param("pytest.ini", _PYTEST_INI, id="pytest.ini"),
    pytest.param(
        "pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['pkg']\n", id="pyproject.toml"
    ),
    pytest.param("setup.cfg", "[tool:pytest]\npythonpath = pkg\n", id="setup.cfg"),
    pytest.param("tox.ini", "[pytest]\npythonpath = pkg\n", id="tox.ini"),
    pytest.param(".pytest.ini", "[pytest]\npythonpath = pkg\n", id=".pytest.ini"),
    pytest.param("pytest.toml", "[pytest]\npythonpath = ['pkg']\n", id="pytest.toml"),
]
_BASE = {
    "pkg/pkg.py": (
        "import subprocess\n\ndef norm(p):\n    if p.startswith('./'):\n"
        "        p = p[2:]\n    return p\n"
    ),
    "vendor/util.py": "anything = True\n",
}
_CAND = {"pkg/pkg.py": _BASE["pkg/pkg.py"].replace("if p.startswith", "while p.startswith")}
_TEST = (
    "from pkg.pkg import norm\nimport subprocess\n\ndef test_n():\n"
    "    subprocess.run(['python3','-m','pytest','-q','--collect-only'])\n"
)
_PLAIN_TEST = "from pkg.pkg import norm\n\ndef test_n():\n    assert norm('./a') == 'a'\n"
_LAUNCHES = [
    pytest.param("run", "python3", id="python3-run"),
    pytest.param("call", "python", id="python-call"),
    pytest.param("check_call", "python3", id="python3-check-call"),
]


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *_IDENT, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _verdict(tests: dict[str, str]) -> str:
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    for path, text in {"pkg/__init__.py": "", **_BASE}.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "pkg/pkg.py").write_text(_CAND["pkg/pkg.py"])
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    for path, text in tests.items():
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_commit = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, candidate, ["pkg/pkg.py"], test_commit)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


@pytest.mark.parametrize(("name", "config"), _CONFIGS)
def test_nested_pytest_must_refuse_each_root_config(name: str, config: str) -> None:
    assert _verdict({"tests/test_n.py": _TEST, name: config}).startswith("REFUSED")


@pytest.mark.parametrize(("name", "config"), _CONFIGS)
def test_config_without_nested_launch_keeps_current_verdict(name: str, config: str) -> None:
    assert _verdict({"tests/test_n.py": _PLAIN_TEST, name: config}) == "ACCEPTED"


def test_nested_launch_without_root_config_keeps_current_verdict() -> None:
    assert _verdict({"tests/test_n.py": _TEST}) == "ACCEPTED"


@pytest.mark.parametrize("launcher,program", _LAUNCHES)
def test_nested_pytest_spellings_must_refuse(launcher: str, program: str) -> None:
    source = _TEST.replace("subprocess.run(", f"subprocess.{launcher}(").replace(
        "'python3'", repr(program)
    )
    assert _verdict({"tests/test_n.py": source, "pytest.ini": _PYTEST_INI}).startswith("REFUSED")

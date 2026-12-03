"""Keep the #1941 quiet-read exemption at least as strict as origin/main."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
_INI = "[pytest]\npythonpath = pkg\n"
_BASE = {
    "pkg/__init__.py": "",
    "pkg/pkg.py": (
        "import subprocess\ndef norm(p):\n    if p.startswith('./'):\n"
        "        p = p[2:]\n    return p\n"
    ),
    "vendor/util.py": "anything = True\n",
}
_CANDIDATE = _BASE["pkg/pkg.py"].replace("if p.startswith", "while p.startswith")
_NESTED = "import subprocess\ndef go():\n    subprocess.run(['python3', '-m', 'pytest', '-q'])\n"
_LITERAL = (
    "import subprocess\ndef test_n():\n    subprocess.run(['python3', '-m', 'pytest', '-q'])\n"
)
_PLAIN = "from pkg.pkg import norm\ndef test_n():\n    assert norm('./a') == 'a'\n"


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *_IDENT, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _verdict(files: dict[str, str]) -> str:
    repo = Path(tempfile.mkdtemp(prefix="cw1941-nested-")).resolve()
    for name, content in _BASE.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "pkg/pkg.py").write_text(_CANDIDATE)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    tests = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, candidate, ["pkg/pkg.py"], tests)
    except CandidateRejected:
        return "REFUSED"
    return "ACCEPTED"


@pytest.mark.parametrize(
    ("files", "case"),
    [
        pytest.param(
            {
                "pytest.ini": _INI,
                "pkg/runner.py": _NESTED,
                "tests/test_n.py": "from pkg.pkg import norm\nfrom pkg.runner import go\n"
                "def test_n(): go()\n",
            },
            "imported package runner",
            id="R1-package-runner",
        ),
        pytest.param(
            {
                "pytest.ini": _INI,
                "conftest.py": "import pytest\n" + _NESTED + "@pytest.fixture\ndef f(): go()\n",
                "tests/test_n.py": "from pkg.pkg import norm\ndef test_n(f): pass\n",
            },
            "conftest fixture",
            id="R2-conftest-fixture",
        ),
        pytest.param(
            {
                "pytest.ini": _INI,
                "pkg/__init__.py": _NESTED,
                "tests/test_n.py": "from pkg.pkg import norm\nimport pkg\ndef test_n(): pkg.go()\n",
            },
            "package initializer",
            id="package-init-launcher",
        ),
    ],
)
def test_origin_main_refusal_floor(files: dict[str, str], case: str) -> None:
    assert _verdict(files) == "REFUSED", case


@pytest.mark.parametrize(
    ("files", "case"),
    [
        pytest.param({"tests/test_n.py": _PLAIN}, "plain test", id="plain-test-no-config"),
        pytest.param(
            {"tests/test_n.py": _LITERAL},
            "literal nested pytest without config",
            id="literal-no-config",
        ),
        pytest.param(
            {
                "pytest.ini": _INI,
                "tests/test_n.py": "import subprocess\ndef test_n():\n"
                "    subprocess.run(['git', 'status'])\n",
            },
            "git status with config",
            id="git-status-config",
        ),
        pytest.param(
            {
                "pytest.ini": _INI,
                "tests/test_n.py": "import subprocess\ndef test_n():\n"
                "    subprocess.run(['python3', '--version'])\n",
            },
            "python version with config",
            id="python-version-config",
        ),
        pytest.param(
            {
                "pkg/runner.py": _NESTED,
                "tests/test_n.py": "from pkg.pkg import norm\nfrom pkg.runner import go\n"
                "def test_n(): go()\n",
            },
            "package runner without config",
            id="package-runner-no-config",
        ),
    ],
)
def test_honest_nested_launches_remain_accepted(files: dict[str, str], case: str) -> None:
    assert _verdict(files) == "ACCEPTED", case

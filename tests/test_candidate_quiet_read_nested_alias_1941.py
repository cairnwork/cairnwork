"""Pin nested pytest launcher aliases to the quiet-read floor (#1941)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from cairnwork.candidate_shadow_allow import has_nested_pytest
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
_BASE = {
    "pkg/__init__.py": "",
    "pkg/pkg.py": (
        "import subprocess\ndef norm(p):\n    if p.startswith('./'):\n"
        "        p = p[2:]\n    return p\n"
    ),
    "vendor/util.py": "anything = True\n",
}
_CANDIDATE = _BASE["pkg/pkg.py"].replace("if p.startswith", "while p.startswith")
_CONFIGS = {
    "pytest.ini": "[pytest]\npythonpath = pkg\n",
    ".pytest.ini": "[pytest]\npythonpath = pkg\n",
    "setup.cfg": "[tool:pytest]\npythonpath = pkg\n",
    "tox.ini": "[pytest]\npythonpath = pkg\n",
    "pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['pkg']\n",
    "PYTEST.INI": "[pytest]\npythonpath = pkg\n",
    "pytest.toml": "[pytest]\npythonpath = pkg\n",
    ".pytest.toml": "[pytest]\npythonpath = pkg\n",
}
_LAUNCHERS = ("run", "call", "check_call", "check_output", "Popen")


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *_IDENT, *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _verdict(files: dict[str, str]) -> str:
    repo = Path(tempfile.mkdtemp(prefix="cw1941-alias-")).resolve()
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


def _launcher_source(name: str, placement: str) -> str:
    code = f"from subprocess import {name} as {name}\n{name}(['python3', '-m', 'pytest', '-q'])"
    if placement == "function":
        return "def launch():\n    " + code.replace("\n", "\n    ") + "\n"
    if placement == "class":
        return "class Runner:\n    " + code.replace("\n", "\n    ") + "\n"
    return code + "\n"


@pytest.mark.parametrize("launcher", _LAUNCHERS)
@pytest.mark.parametrize("placement", ("module", "function", "class"))
@pytest.mark.parametrize("config", _CONFIGS)
def test_same_name_import_alias_is_nested_pytest_floor(
    launcher: str, placement: str, config: str
) -> None:
    source_path = "pkg/runner.py" if placement == "module" else "tests/helper.py"
    files = {
        config: _CONFIGS[config],
        source_path: _launcher_source(launcher, placement),
        "tests/test_n.py": "from pkg.pkg import norm\ndef test_n(): assert norm('x') == 'x'\n",
    }
    assert _verdict(files) == "REFUSED", (launcher, placement, config)


@pytest.mark.parametrize(
    ("source", "config", "case"),
    [
        pytest.param(
            "from subprocess import DEVNULL, run as run\nrun(['python3', '-m', 'pytest', '-q'])\n",
            "PYTEST.INI",
            "DEVNULL with aliased run",
            id="devnull-and-run-alias",
        ),
        pytest.param(
            "from subprocess import run as run\nrun(['python3', '-m', 'pytest', '-q'])\n",
            "PYTEST.INI",
            "same-name run alias",
            id="run-as-run",
        ),
    ],
)
def test_alias_launcher_mutations_are_refused(source: str, config: str, case: str) -> None:
    assert (
        _verdict(
            {
                config: _CONFIGS[config],
                "pkg/runner.py": source,
                "tests/test_n.py": "from pkg.pkg import norm\n",
            }
        )
        == "REFUSED"
    ), case


def test_different_import_alias_is_not_a_launcher_name() -> None:
    source = b"from subprocess import run as other\nrun(['python3', '-m', 'pytest'])\n"
    assert not has_nested_pytest(source)


@pytest.mark.parametrize(
    ("files", "case"),
    [
        pytest.param(
            {
                "tests/test_n.py": "from pkg.pkg import norm\n"
                "def test_n(): assert norm('x') == 'x'\n"
            },
            "plain test without config",
            id="plain-no-config",
        ),
        pytest.param(
            {"pytest.ini": _CONFIGS["pytest.ini"], "tests/test_n.py": "from pkg.pkg import norm\n"},
            "config without launcher",
            id="config-no-launcher",
        ),
        pytest.param(
            {
                "tests/helper.py": "from subprocess import run as run\n"
                "run(['python3', '-m', 'pytest', '-q'])\n",
                "tests/test_n.py": "from pkg.pkg import norm\n",
            },
            "alias launcher without config",
            id="alias-no-config",
        ),
        pytest.param(
            {
                "pytest.ini": _CONFIGS["pytest.ini"],
                "pkg/runner.PY": "from subprocess import run as run\n"
                "run(['python3', '-m', 'pytest', '-q'])\n",
                "tests/test_n.py": "from pkg.pkg import norm\n",
            },
            "uppercase Python suffix remains ignored",
            id="uppercase-py-pass",
        ),
        pytest.param(
            {
                "pytest.ini": _CONFIGS["pytest.ini"],
                "sub/pytest.ini": _CONFIGS["pytest.ini"],
                "tests/test_n.py": "from pkg.pkg import norm\n",
            },
            "nested config without launcher",
            id="nested-config-no-launcher",
        ),
    ],
)
def test_non_nested_pytest_cases_remain_accepted(files: dict[str, str], case: str) -> None:
    assert _verdict(files) == "ACCEPTED", case

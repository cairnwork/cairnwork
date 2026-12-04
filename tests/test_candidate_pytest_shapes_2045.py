"""#2045 shared shape checks: the live pytest config, real environment writes, real pytest runs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import cairnwork
from cairnwork.candidate_pytest_shapes import (
    selected_pytest_configs,
)


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _configs(tmp_path: Path, files: dict[str, str]) -> tuple[dict[str, tuple], tuple[str, ...]]:
    _git(tmp_path, "init", "-q")
    for name, body in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(body)
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-q", "-m", "c")
    configs, reasons = selected_pytest_configs(tmp_path, _git(tmp_path, "rev-parse", "HEAD"), files)
    return {c.path: (c.here, c.pythonpath, c.addopts) for c in configs}, reasons


INI = "[pytest]\npythonpath = a b\naddopts = -p plugx\n"
ROOT = {"pytest.ini": ("", ("a", "b"), ("-p plugx",))}
PICK = [
    ({"pytest.ini": INI, "vendor/pytest.ini": INI}, ROOT),
    ({"vendor/pytest.ini": INI, "vendor/m.py": ""}, {}),
    ({"pytest.ini": "", "t/pytest.ini": INI, "t/test_a.py": ""}, {"pytest.ini", "t/pytest.ini"}),
    ({"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["p"]\n'}, {"pyproject.toml"}),
    ({"pyproject.toml": "", "tox.ini": "[tox]\n", "setup.cfg": "[tool:pytest]\n"}, {"setup.cfg"}),
    ({"tox.ini": "[pytest]\naddopts = -q\n", "setup.cfg": "[tool:pytest]\n"}, {"tox.ini"}),
    ({"pyproject.toml": '[tool.pytest]\naddopts = ["-x", "-q"]\n'}, {"pyproject.toml"}),
]


@pytest.mark.parametrize(("files", "picked"), PICK)
def test_only_the_config_pytest_picks_counts(tmp_path: Path, files: dict, picked) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == picked if isinstance(picked, dict) else set(configs) == picked


BROKEN = [
    ("pytest.ini", "[pytest\n"),
    ("pytest.ini", "[pytest]\na = 1\na = 2\n"),
    ("pytest.toml", "[pytest\n"),
    ("pytest.toml", "[pytest]\npythonpath = [1]\n"),
    ("pytest.toml", "[pytest]\naddopts = [2]\n"),
    ("Pytest.INI", "[pytest]\n"),
    ("pytest.ini", "[pytest]\npython_paths = vendor\n"),  # a plugin option pytest ignores
    ("pyproject.toml", '[tool.pytest.ini_options]\npython_paths = ["vendor"]\n'),
]


@pytest.mark.parametrize(("leaf", "body"), BROKEN)
def test_unreadable_or_ambiguous_config_is_reported(tmp_path: Path, leaf: str, body: str) -> None:
    configs, reasons = _configs(tmp_path, {leaf: body})
    assert reasons and leaf in configs


PP = [("PYTHONPATH", "'v'")]


def test_only_the_new_readers_import_the_helper() -> None:
    """A helper only: no verdict module imports it, so merging it moves no verdict."""
    readers = (
        "candidate_pytest_shapes",
        "candidate_added_roots",
        "candidate_added_writers",
        "candidate_added_names",
        "candidate_added_provided",
    )
    py = Path(cairnwork.__file__).parent.rglob("*.py")
    name = "candidate_pytest_shapes"
    users = [p.name for p in py if p.stem not in readers and name in p.read_text()]
    assert users == []

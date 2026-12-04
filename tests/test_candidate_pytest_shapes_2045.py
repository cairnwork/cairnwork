"""#2045 shared shape checks: the live pytest config, real environment writes, real pytest runs."""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

import pytest

import cairnwork
from cairnwork.candidate_pytest_shapes import (
    env_writes,
    import_aliases,
    pytest_args,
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
]


@pytest.mark.parametrize(("leaf", "body"), BROKEN)
def test_unreadable_or_ambiguous_config_is_reported(tmp_path: Path, leaf: str, body: str) -> None:
    configs, reasons = _configs(tmp_path, {leaf: body})
    assert reasons and leaf in configs


def _calls(source: str) -> tuple[list[ast.AST], dict[str, str]]:
    tree = ast.parse(source)
    return list(ast.walk(tree)), import_aliases(tree)


def _env(source: str) -> list[tuple[str | None, str | None]]:
    nodes, aliases = _calls(source)
    pairs = [pair for node in nodes for pair in env_writes(node, aliases)]
    return [(k, None if v is None else ast.unparse(v)) for k, v in pairs]


PP = [("PYTHONPATH", "'v'")]
ENV = [
    ("import os\nos.environ['PYTHONPATH'] = 'v'", PP),
    ("from os import environ as e\ne['PYTHONPATH'] += 'v'", PP),
    ("import os as o\no.environ.update({'PYTHONPATH': 'v'}, A='b')", [*PP, ("A", "'b'")]),
    ("import os\nos.environ.setdefault('PYTHONPATH', 'v')", PP),
    ("import os\nos.putenv('PYTHONPATH', 'v')", PP),
    ("def t(monkeypatch):\n    monkeypatch.setenv('PYTHONPATH', 'v')", PP),
    ("def s(session):\n    session.env['PYTHONPATH'] = 'v'", PP),
    ("import subprocess as s\ns.run(['x'], env={**os.environ, 'PYTHONPATH': 'v'})", PP),
    ("def s(session):\n    session.run('pytest', env=dict(PYTHONPATH='v'))", PP),
    ("import os\nos.environ.update(build_env())", [(None, None)]),
    ("import subprocess as sp\nsp.run(['x'], env=env)", [(None, None)]),
    ("import os\nos.environ[name] = value", [(None, "value")]),
    ("import os\nos.environ.update(**extra)", [(None, "extra")]),
    ("import subprocess as s\ns.run(['x'], env={**base, 'A': 'b'})", [(None, None), ("A", "'b'")]),
]
QUIET = [
    "OPTIONS = {'PYTHONPATH': 'vendor'}",
    "'''Set PYTHONPATH=vendor and run pytest -p plugx.'''",
    "import subprocess, os\nsubprocess.run(['x'], env=os.environ.copy())",
    "import subprocess\nsubprocess.run(['y'], env=None)",
    "import os\nenv = {**os.environ, 'PYTHONPATH': 'vendor'}\nprint(os.environ['PYTHONPATH'])",
    "import os\nos.environ.get('PYTHONPATH')\nconfig.update({'PYTHONPATH': 'v'})",
]


@pytest.mark.parametrize(("source", "expected"), [*ENV, *((q, []) for q in QUIET)])
def test_only_real_environment_writes_count(source: str, expected: list) -> None:
    assert _env(source) == expected


def _pytest(source: str) -> list:
    nodes, aliases = _calls(source)
    found = [pytest_args(n, aliases) for n in nodes if isinstance(n, ast.Call)]
    return [args for args in found if args is not None]


RUNS = [
    ("import pytest\npytest.main(['-p', 'plugx', name])", [["-p", "plugx", None]]),
    ("import pytest\npytest.main('-p plugx')", [["-p", "plugx"]]),
    ("import subprocess\nsubprocess.run(['pytest', '-pplugx'])", [["-pplugx"]]),
    ("import subprocess as s, sys\ns.call([sys.executable, '-m', 'pytest', '-x'])", [["-x"]]),
    ("from subprocess import run as r\nr('py.test -p plugx', shell=True)", [["-p", "plugx"]]),
    ("def s(session):\n    session.run('pytest', '-p', 'plugx')", [["-p", "plugx"]]),
    ("import subprocess\nsubprocess.run(f'python -m {name}', shell=True)", [[None]]),
    ("import os\nos.system(command)", [[None]]),
    ("import subprocess\nsubprocess.run(argv)", [[None]]),
]
NO_RUN = [
    "ARGS = ['pytest', '-p', 'plugx']",
    "'''Run pytest -p plugx by hand.'''",
    "import subprocess\nsubprocess.run(['git', 'status'])\nprint('pytest -p plugx')",
    "import subprocess, sys\nsubprocess.run([sys.executable, 'tool.py'], check=True)",
]


@pytest.mark.parametrize(("source", "expected"), [*RUNS, *((n, []) for n in NO_RUN)])
def test_only_real_pytest_runs_count(source: str, expected: list) -> None:
    assert _pytest(source) == expected


def test_aliases_undo_import_renames() -> None:
    source = "import importlib as il\nfrom unittest.mock import patch as p\nimport os.path\n"
    aliases = import_aliases(ast.parse(source))
    assert aliases == {"il": "importlib", "p": "unittest.mock.patch", "os": "os"}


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

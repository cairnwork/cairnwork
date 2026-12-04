"""#2045 shared shape check, part 2: real environment writes."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import env_writes, import_aliases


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


def test_aliases_undo_import_renames() -> None:
    source = "import importlib as il\nfrom unittest.mock import patch as p\nimport os.path\n"
    aliases = import_aliases(ast.parse(source))
    assert aliases == {"il": "importlib", "p": "unittest.mock.patch", "os": "os"}

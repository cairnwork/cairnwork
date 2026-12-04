"""#2045 shared shape check, part 2: real environment writes."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import (
    env_writes,
    import_aliases,
    module_env_writes,
    module_pytest_runs,
)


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


def _keys(source: str) -> set:
    tree = ast.parse("import os\n" + source)
    return {key for key, _ in module_env_writes(tree, import_aliases(tree))}


D = "{'PYTHONPATH': 'v'}"
E = "e['PYTHONPATH'] = 'v'"
POPEN = f"subprocess.Popen(['x'], -1, None, None, None, None, None, True, False, None, {D})"
BLOCK = [
    f"mock.patch.dict(os.environ, values={D}).start()",
    f"mock.patch.dict(in_dict='os.environ', values={D}).start()",
    f"os.environ.__ior__({D})",
    "os.environb[b'PYTHONPATH'] = b'v'",
    "monkeypatch.setitem(os.environ, 'PYTHONPATH', 'v')",
    f"for e in (os.environ,):\n    {E}",
    f"def g(e=os.environ):\n    {E}",
    f"e = os.environ if c else {{}}\n{E}",
    f"e = x or os.environ\n{E}",
    f"a, b = os.environ, 1\na{E[1:]}",
    f"envs = [os.environ]\nenvs[0]{E[1:]}",
    f"f = lambda: os.environ\nf(){E[1:]}",
    f"dict.__ior__(os.environ, {D})",
    f"dict.update(os.environ, {D})",
    f"os.environ |= {D}",
    "os.environ['PYTHONPATH']: str = 'v'",
    "os.environ['PYTHONPATH'], x = 'v', 1",
    "for os.environ['PYTHONPATH'] in ['v']:\n    pass",
    "with open('f') as os.environ['PYTHONPATH']:\n    pass",
    f"e = os.environ\n{E}",
    "from os import *\nenviron['PYTHONPATH'] = 'v'",
    "subprocess.run(['x'], **opts)",
    "asyncio.create_subprocess_exec('x', *args)",
    POPEN,
    f"session.run_always('x', env={D})",
    f"asyncio.create_subprocess_exec('x', env={D})",
    f"os.execve('/bin/x', ['x'], {D})",
    f"os.execle('/bin/x', 'x', {D})",
    f"os.spawnve(0, '/bin/x', ['x'], {D})",
    f"os.posix_spawn('/bin/x', ['x'], {D})",
    "os = None\nos.environ['PYTHONPATH'] = 'v'",
    "def f(os):\n    os.environ['PYTHONPATH'] = 'v'",
    "from . import os\nos.environ['PYTHONPATH'] = 'v'",
    f"import subprocess as r\nimport json as r\nr.run(['x'], env={D})",
]
QUIET_ENV = [
    "os.environ.get('PYTHONPATH', os.getcwd())",
    "os.getenv('PYTHONPATH', d)",
    "monkeypatch.setenv('HOME', 'h')",
    "os.environ.setdefault('LANG', 'C')\nos.environ['X'] = 'y'",
    "subprocess.run(['git', 'x'], cwd='pkg', env={'HOME': 'h'})",
    "env = {**os.environ, 'LANG': 'C'}",
    "mock.patch.dict(os.environ, {'HOME': 'h'}, clear=True).start()",
    "print(sys.path)\nfor k in os.environ:\n    print(k)",
    "if 'A' in os.environ and len(os.environ) and dict(os.environ):\n    print(os.environ['A'])",
    "subprocess.run(['x'], env=os.environ)\nenv = dict(os.environ.items())",
]


@pytest.mark.parametrize("source", BLOCK)
def test_an_environment_write_is_named_or_unseen(source: str) -> None:
    assert {"PYTHONPATH", None} & _keys(source)


@pytest.mark.parametrize("source", QUIET_ENV)
def test_known_environment_reads_and_other_keys_stay_quiet(source: str) -> None:
    assert not {"PYTHONPATH", None} & _keys(source)


def _pytest(source: str) -> list:
    module = ast.parse(source)
    return module_pytest_runs(module, import_aliases(module))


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

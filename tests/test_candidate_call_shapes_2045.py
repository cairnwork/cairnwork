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


def _p(code: str) -> str:
    return f"import subprocess, os, sys, pytest, runpy, asyncio\n{code}"


SEEN = [
    ("os.execve('python', ['python', '-m', 'pytest', '-p', 'x'], {'A': 'v'})", [["-p", "x"]]),
    ("os.execvpe('pytest', ['pytest', '-p', 'x'], {'A': 'v'})", [["-p", "x"]]),
    ("os.execle('/bin/python3', 'py', '-m', 'pytest', '-p', 'x', {'A': 'v'})", [["-p", "x"]]),
    ("os.spawnve(os.P_WAIT, 'pytest', ['pytest', '-p', 'x'], {'A': 'v'})", [["-p", "x"]]),
    ("os.posix_spawn('pytest', ['pytest', '-p', 'x'], {'A': 'v'})", [["-p", "x"]]),
    ("os.spawnlp(os.P_WAIT, 'pytest', 'pytest', '-p', 'x')", [["-p", "x"]]),
    ("os.execv(sys.executable, [sys.executable, '-m', 'pytest'])", [[]]),
    ("os.execvp('pytest', ['pytest'])", [[]]),
    ("subprocess.run('pytest')", [[]]),
    ("subprocess.run(['python', '-mpytest', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['python', '-Impytest', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['python', '-m', 'pytest.__main__', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['python3', '-m', '_pytest', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['/u/bin/pytest-3', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['pytest.exe', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(['py.test', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.run(args=['pytest', '-p', 'x'])", [["-p", "x"]]),
    ("subprocess.Popen(['t', '-p', 'x'], executable='pytest')", [["-p", "x"]]),
    ("subprocess.Popen(['t', '-p', 'x'], executable=prog)", [[None]]),
    ("asyncio.create_subprocess_exec('pytest', '-p', 'x')", [["-p", "x"]]),
    ("asyncio.create_subprocess_shell('pytest -p x')", [["-p", "x"]]),
    ("asyncio.create_subprocess_exec(*argv)", [[None]]),
    ("pytest.cmdline.main(['-p', 'x'])", [["-p", "x"]]),
    ("import _pytest.config\n_pytest.config.main(['-p', 'x'])", [["-p", "x"]]),
    ("def s(session):\n    session.run_always('pytest', '-p', 'x')", [["-p", "x"]]),
]
UNSEEN_RUNS = [
    "subprocess.run(['sh', '-c', 'pytest -p x'])",
    "subprocess.run('bash -lc \"pytest -p x\"', shell=True)",
    "subprocess.run(['sh', '-c', script])",
    "subprocess.run('true&&python -mpytest -p x', shell=True)",
    "subprocess.run(['python', '-c', 'import pytest; pytest.main([\"-p\", \"x\"])'])",
    "pytest.main(**kw)",
    "pytest.main()",
    "pytest.main(*args)",
    "pytest.console_main()",
    "runpy.run_module('pytest')",
    "runpy.run_path(path)",
    "m = pytest.main\nm(['-p', 'x'])",
    "getattr(pytest, name)(['-p', 'x'])",
    "subprocess.run(['x'], **opts)",
    "import subprocess as s\ns = object()\ns.run(['pytest', '-p', 'x'])",
    "import os\ndef f(os):\n    os.execv('pytest', ['pytest'])",
]
QUIET_RUNS = [
    "subprocess.run('pytest -p x')",
    "subprocess.run(['sh', '-c', 'ls'])",
    "subprocess.run(['python', '-c', 'print(1)'])",
    "subprocess.run(['python', '-m', 'pip', 'install', 'x'])",
    "runpy.run_module('json')",
    "os.execv('/bin/ls', ['ls'])",
]


@pytest.mark.parametrize(("code", "expected"), SEEN)
def test_every_pytest_launch_shape_is_read(code: str, expected: list) -> None:
    assert _pytest(_p(code)) == expected


@pytest.mark.parametrize("code", UNSEEN_RUNS)
def test_a_run_that_cannot_be_read_exactly_is_unseen(code: str) -> None:
    assert [None] in _pytest(_p(code))


@pytest.mark.parametrize("code", QUIET_RUNS)
def test_a_known_command_that_is_not_pytest_is_no_run(code: str) -> None:
    assert _pytest(_p(code)) == []


def test_the_argv_words_of_any_command_give_the_pytest_args() -> None:
    argv_pytest_args = __import__(
        "cairnwork.candidate_call_shapes", fromlist=["x"]
    ).argv_pytest_args
    assert argv_pytest_args(["tox", "-e", "py"]) is None
    assert argv_pytest_args(["bash", "-lc", "cd d && pytest"]) == [None]
    assert argv_pytest_args(["python", "-mpytest", "-x"]) == ["-x"]
    assert argv_pytest_args(["python", "-m", "coverage", "run", "-m", "pytest", "-x"]) == ["-x"]

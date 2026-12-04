"""#2045 shared shape check, part 3: real pytest runs."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import import_aliases
from cairnwork.candidate_run_shapes import argv_pytest_args, module_pytest_runs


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
    assert argv_pytest_args(["tox", "-e", "py"]) is None
    assert argv_pytest_args(["bash", "-lc", "cd d && pytest"]) == [None]
    assert argv_pytest_args(["python", "-mpytest", "-x"]) == ["-x"]
    assert argv_pytest_args(["python", "-m", "coverage", "run", "-m", "pytest", "-x"]) == ["-x"]

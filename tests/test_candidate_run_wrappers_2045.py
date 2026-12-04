"""#2045 shared shape check, part 3b: a command line inside one word, python option groups,
and a runner taken as a value. Each row was read as "no run" before."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import import_aliases
from cairnwork.candidate_run_shapes import argv_pytest_args, module_pytest_runs

PRE = "import subprocess, os, sys, pytest, asyncio, functools, threading, itertools\n"
WRAPPERS = (
    "env -S",
    "su -c",
    "timeout 5",
    "ssh h",
    "watch",
    "sudo -s",
    "docker exec c",
    "flock -c f",
)
LINES = (
    "uv run pytest -p x",
    "cd d && pytest -p x",
    "cd d; pytest",
    "FOO=1 pytest -p x",
    "PYTHONPATH=. pytest -p x",
    "exec pytest -p x",
    "time pytest -p x",
    "env pytest -p x",
    "poetry run pytest -p x",
    "pipenv run pytest -p x",
    "hatch run pytest -p x",
    "coverage run -m pytest -p x",
    "sh -c 'pytest -p x'",
    "nice -n 5 nohup pytest -p x",
    "bash -c 'pytest -p x'",
)
OPTS = (
    "-IW', 'error",
    "-BX', 'dev",
    "-uW', 'd",
    "-bbW', 'error",
    "--check-hash-based-pycs', 'always",
)
LAUNCHERS = ("'python'", "'python3'", "'pypy3'", "sys.executable")
VALUES = [
    "functools.partial(subprocess.run, ['pytest', '-p', 'x'])()",
    "list(map(subprocess.run, [['pytest', '-p', 'x']]))",
    "[subprocess.run][0](['pytest', '-p', 'x'])",
    "{'r': subprocess.run}['r'](['pytest', '-p', 'x'])",
    "r = subprocess.run if c else None\nr(['pytest', '-p', 'x'])",
    "loop.run_in_executor(None, subprocess.run, ['pytest', '-p', 'x'])",
    "loop.run_in_executor(None, os.system, 'pytest -p x')",
    "asyncio.to_thread(subprocess.run, ['pytest', '-p', 'x'])",
    "threading.Thread(target=subprocess.run, args=(['pytest', '-p', 'x'],)).start()",
    "functools.partial(os.system, 'pytest -p x')()",
    "list(itertools.starmap(subprocess.run, [(['pytest', '-p', 'x'],)]))",
    "functools.partial(os.execv, 'pytest', ['pytest'])()",
]
SHELL_PREFIXES = (  # the three spellings the first round left to a later PR
    "subprocess.run(['env', 'A=1', 'pytest', '-p', 'x'])",
    "subprocess.run('PYTHONPATH=. pytest -p x', shell=True)",
    "subprocess.run(['sh', '-c', 'pytest -p x'])",
    "subprocess.run(['env', 'A=1 pytest -p x'])",
)
QUIET = [
    "subprocess.run(['git', 'commit', '-m', 'fix pytest runner'])",
    "subprocess.run(['git', 'status'])",
    "os.system('echo a;echo b')",
    "subprocess.run('make test', shell=True)",
    "subprocess.run(['sh', '-c', 'git status; ls | wc'])",
    "subprocess.run(['ruff', 'check'])",
    "subprocess.run(['ssh', 'h', 'ls -l'])",
    "subprocess.run(['su', '-c', 'make all'])",
    "subprocess.run([sys.executable, '-IW', 'error', '-c', 'print(1)'])",
    "d = {'r': subprocess}\nprint(subprocess.PIPE)",
]


def _runs(code: str) -> list:
    module = ast.parse(PRE + code)
    return module_pytest_runs(module, import_aliases(module))


def _unseen_or_exact(runs: list) -> bool:
    return bool(runs) and all(r == ["-p", "x"] or None in r for r in runs)


@pytest.mark.parametrize("line", LINES)
@pytest.mark.parametrize("wrapper", WRAPPERS)
def test_a_command_line_in_one_word_is_never_no_run(wrapper: str, line: str) -> None:
    words = ", ".join(repr(w) for w in wrapper.split())
    assert _unseen_or_exact(_runs(f"subprocess.run([{words}, {line!r}])"))


@pytest.mark.parametrize("opts", OPTS)
@pytest.mark.parametrize("launcher", LAUNCHERS)
def test_python_option_groups_that_take_a_value_are_skipped(launcher: str, opts: str) -> None:
    assert _runs(f"subprocess.run([{launcher}, '{opts}', '-mpytest', '-p', 'x'])") == [["-p", "x"]]
    assert _runs(f"subprocess.run([{launcher}, '{opts}', '-m', 'pytest'])") == [[]]


@pytest.mark.parametrize("code", VALUES)
def test_a_runner_taken_as_a_value_is_unseen(code: str) -> None:
    assert [None] in _runs(code)


def test_a_backslash_can_hide_a_word_break() -> None:
    assert _runs("os.system('py\\\\\\ntest -p x')") == [[None]]  # kills the _OBSCURE mutant


@pytest.mark.parametrize("code", SHELL_PREFIXES)
def test_env_and_shell_prefixes_and_sh_c_are_read(code: str) -> None:
    assert _unseen_or_exact(_runs(code))


@pytest.mark.parametrize("code", QUIET)
def test_a_command_that_is_not_pytest_stays_no_run(code: str) -> None:
    assert _runs(code) == []


GLUED = [  # from the #2074 review: tox's ignore-exit-code dash is glued to the program
    (["-pytest", "-p", "plugx"], ["-p", "plugx"]),
    (["-py.test", "-p", "plugx"], ["-p", "plugx"]),
    (["-python", "-mpytest", "-p", "plugx"], ["-p", "plugx"]),
    (["-sh", "-c", "pytest -p plugx"], [None]),
    (["-python", "-c", "import pytest; pytest.main(['-p','plugx'])"], [None]),
    (["env", "PYTHONPATH=vendor", "pytest", "-q"], [None]),
    (["env", "PYTEST_ADDOPTS=-p plugx", "pytest"], [None]),
    (["env", "PYTEST_PLUGINS=plugx", "pytest"], [None]),
    (["env", "PYTHONPATH=vendor", "python", "-mpytest"], [None]),
    (["env", "--env-file", "e", "pytest"], [None]),
    (["env", "A=1", "pytest", "-q"], ["-q"]),
    (["-pip", "install", "x"], None),
]


@pytest.mark.parametrize(("words", "expected"), GLUED)
def test_a_glued_dash_and_env_that_sets_pytest_inputs_are_read(
    words: list, expected: object
) -> None:
    assert argv_pytest_args(words) == expected

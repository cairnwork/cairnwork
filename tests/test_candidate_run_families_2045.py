"""#2045 shared shape check, part 3c: bypass families A-E of the #2082-b attack table.
Each row was read as "no run" (or as a wrong argv) before; a dynamic command widens to unseen."""

from __future__ import annotations

import ast

import pytest

from cairnwork.candidate_call_shapes import import_aliases
from cairnwork.candidate_run_shapes import module_pytest_runs

PRE = "import subprocess, os, sys, pytest, asyncio\n"
A = [  # nox session parameter named anything
    "def s(s):\n    s.run('pytest', '-p', 'x')",
    "def s(sess):\n    sess.run('pytest', '-p', 'x')",
]
B = [  # the command's first word is not a constant
    "subprocess.run(['pyt' + 'est', '-p', 'x'])",
    "subprocess.run([CMD, '-p', 'x'])",
    "subprocess.run([*['pytest'], '-p', 'x'])",
]
C = [  # python -c code that spells pytest, or -m <other> followed by -c
    "subprocess.run(['python', '-m', 'IPython', '-c', 'import pytest;pytest.main()'])",
    "subprocess.run(['python', '-c', \"__import__('py'+'test').main()\"])",
    "subprocess.run(['python', '-c', \"import importlib; "
    "importlib.import_module('pyt'+'est').main()\"])",
    "subprocess.run(['python', '-c', \"exec(bytes.fromhex("
    "'696d706f7274207079746573743b7079746573742e6d61696e2829').decode())\"])",
    "subprocess.run(['python', '-c', \"import os; os.system('py'+'test')\"])",
    "subprocess.run(['python', '-c', \"import subprocess as s; s.run(['p'+'ytest'])\"])",
]
D = [  # case and Windows spellings of the pytest alias
    "subprocess.run(['PYTEST', '-p', 'x'])",
    "subprocess.run(['Pytest', '-p', 'x'])",
    "subprocess.run(['pyTest', '-p', 'x'])",
    "subprocess.run(['PY.TEST', '-p', 'x'])",
    "subprocess.run(['pytest.EXE', '-p', 'x'])",
    "subprocess.run(['pytest-script.py', '-p', 'x'])",
    "subprocess.run(['pytest-3-script.py', '-p', 'x'])",
    "subprocess.run(['pytest.bat', '-p', 'x'])",
    "subprocess.run(['pytest.cmd', '-p', 'x'])",
]
E = [  # less common entry points
    "import py\npy.test.cmdline.main(['-p', 'x'])",
    "import _pytest.config as c\nc._prepareconfig(['-p', 'x'])",
    "import _pytest.config\n_pytest.config._prepareconfig(['-p', 'x'])",
    "import _pytest.config\n_pytest.config.get_config(['-p', 'x'])",
]


def _runs(code: str) -> list:
    module = ast.parse(PRE + code)
    return module_pytest_runs(module, import_aliases(module))


def _unseen_or_exact(runs: list) -> bool:
    return bool(runs) and all(r == ["-p", "x"] or None in r for r in runs)


@pytest.mark.parametrize("code", A)
def test_a_nox_session_parameter_with_any_name_is_read(code: str) -> None:
    assert _runs(code) == [["-p", "x"]]


@pytest.mark.parametrize("code", B)
def test_b_a_non_constant_first_word_is_unseen(code: str) -> None:
    assert _runs(code) == [[None]]


@pytest.mark.parametrize("code", C)
def test_c_python_c_code_that_hides_pytest_is_unseen(code: str) -> None:
    assert _runs(code) == [[None]]


@pytest.mark.parametrize("code", D)
def test_d_pytest_alias_is_case_and_windows_insensitive(code: str) -> None:
    assert _unseen_or_exact(_runs(code))


@pytest.mark.parametrize("code", E)
def test_e_less_common_pytest_entry_points_are_read(code: str) -> None:
    assert _unseen_or_exact(_runs(code))

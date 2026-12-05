"""#2095: launcher detection counts real launch shapes only: spawn / exec / popen-family calls
whose argv is not all literal, names a Python interpreter or starts with a shell, ``env`` or a
wrapper; ``shell=True``; process pools; launch functions taken as values. A literal non-Python
argv (``git``, ``echo``) and ordinary imports, names and strings are not launchers."""

import ast

import pytest

from cairnwork.candidate_stdlib_imports import _has_program_launcher
from tests.test_candidate_stdlib_root_1829 import BODY, _gate

SP = "import subprocess\n"


def _flag(source: str) -> bool:
    return _has_program_launcher(ast.parse(source))


# Family A: shells, wrappers and interpreter spellings as argv[0] (the Issue's first list).
@pytest.mark.parametrize(
    "argv",
    (
        "['sh', '-c', \"cd pkg && python -c 'import json'\"]",
        "['bash', '-c', 'python x.py']",
        "['env', 'python3', 'x.py']",
        "['uv', 'run', 'x.py']",
        "['pytest', '-q']",
        "['tox']",
        "['coverage', 'run', 'x.py']",
        "['python3.13t', 'x.py']",
        "['pypy3', 'x.py']",
        "['make', 'test']",
        "['PYTHON3', 'x.py']",
    ),
)
def test_shell_and_wrapper_argv_is_a_launcher(argv):
    assert _flag(f"{SP}subprocess.run({argv})\n")


@pytest.mark.parametrize(
    "source",
    (
        f"{SP}subprocess.run(['ls', '-la'])\n",
        f"{SP}subprocess.check_output(('cat', 'a.txt'), text=True, cwd='x')\n",
        f"{SP}subprocess.run(['echo', 'hi'], capture_output=True, check=True)\n",
        f"{SP}subprocess.run(['printf', 'x'], check=True, timeout=5)\n",
        f"{SP}subprocess.run(['git', 'init'], check=True)\n",
        f"{SP}subprocess.run(['./git', 'status'])\n",
        f"{SP}subprocess.run('git status')\n",
    ),
)
def test_literal_known_non_python_argv_is_not_a_launcher(source):
    assert not _flag(source)


# Family B: shell strings through os.system / os.popen / shell=True.
@pytest.mark.parametrize(
    "source",
    (
        "import os\nos.system('cd pkg && python -c \"import json\"')\n",
        "import os\nos.system('PYTHONPATH=pkg python x.py')\n",
        "import os\nos.system('git status; python x.py')\n",
        "import os\nos.popen('git status')\n",
        f"{SP}subprocess.run('git status && python x.py', shell=True)\n",
        f"{SP}subprocess.run(['git', 'status'], shell=True)\n",
    ),
)
def test_shell_strings_are_launchers(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        "import os\nos.path.join('a', 'b')\nos.getcwd()\n",
        "import os\nos.makedirs('x', exist_ok=True)\n",
        "import os\nH = os.environ.get('HOME')\nB = 'HOME' in os.environ\nE = dict(os.environ)\n",
    ),
)
def test_os_without_spawn_is_not_a_launcher(source):
    assert not _flag(source)


# Family C: spawn APIs outside main's list.
@pytest.mark.parametrize(
    "source",
    (
        f"{SP}subprocess.getoutput('python x.py')\n",
        f"{SP}subprocess.getstatusoutput('python x.py')\n",
        "import os\nos.spawnv(os.P_WAIT, '/bin/sh', ['sh'])\n",
        "import os\nos.posix_spawnp('sh', ['sh'], {})\n",
        "import asyncio\nasyncio.create_subprocess_exec('sh', '-c', 'x')\n",
        "import asyncio\nasyncio.create_subprocess_shell('python x.py')\n",
        "import asyncio\nloop = asyncio.new_event_loop()\nloop.subprocess_exec(None, 'sh')\n",
        "import pty\npty.spawn(['sh'])\n",
        "import os\nif os.fork() == 0:\n    os.execv('/bin/sh', ['sh'])\n",
        "import multiprocessing\nmultiprocessing.Process(target=print).start()\n",
        "from concurrent.futures import ProcessPoolExecutor\nProcessPoolExecutor()\n",
        "import concurrent.futures as cf\ncf.ProcessPoolExecutor()\n",
        "import multiprocessing as mp\nmp.get_context('spawn').Pool(1)\n",
        "from concurrent.futures import process\nprocess.mp.Process(target=print).start()\n",
        "import os\nos.spawnv(mode, '/bin/echo', ['echo'])\n",
        "import runpy\nrunpy.run_path('pkg/x.py')\n",
    ),
)
def test_unlisted_spawn_apis_are_launchers(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        "import asyncio\n\nasync def main():\n    return 1\n\nasyncio.run(main())\n",
        "from concurrent.futures import ThreadPoolExecutor\nThreadPoolExecutor().submit(print)\n",
        "import threading\nthreading.Thread(target=print).start()\n",
    ),
)
def test_non_spawn_concurrency_is_not_a_launcher(source):
    assert not _flag(source)


# Family D: a launch reached through an alias, a value or a by-name lookup.
@pytest.mark.parametrize(
    "source",
    (
        "import subprocess as s\ns.run(['sh', '-c', 'x'])\n",
        "from subprocess import run\nrun(['env', 'python3'])\n",
        "from subprocess import run as r\nr(['sh'])\n",
        f"{SP}r = subprocess.run\nr(['echo', 'x'])\n",
        f"import functools\n{SP}functools.partial(subprocess.run, ['sh'])()\n",
        "from subprocess import *\n",
        "import importlib\nimportlib.import_module('subprocess').run(['sh'])\n",
        "__import__('subprocess').run(['sh'])\n",
        "import os\ngetattr(os, 'sys' + 'tem')('sh')\n",
        "import os\nname = 'x'\ngetattr(os, name)('sh')\n",
        "import os\ngetattr(os, 'system')('echo x')\n",
        "import os as o\no.system('echo x')\n",
    ),
)
def test_indirect_spawn_reach_is_a_launcher(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        "import importlib\nimportlib.import_module('json')\n",
        "class A:\n    x = 1\n\ngetattr(A, 'x')\n",
        "import os\nP = getattr(os, 'sep')\n",
        "import re\nre.compile('a+')\n",
        "def run(x):\n    return x\n\nrun(1)\n",
        'def f():\n    """Runs a subprocess for docs only."""\n    return 1\n',
        "from .trace import ok\n\n\ndef f():\n    return ok()\n",
        f"{SP}def f(subprocess):\n    subprocess.run(['git', 'status'])\n",
    ),
)
def test_benign_reflection_and_names_are_not_launchers(source):
    assert not _flag(source)


# Ordinary code: imports, reflection, environment and words are not launch shapes (#2098 review:
# the earlier allowlist / word rules flagged 20 of 22 real packages).
@pytest.mark.parametrize(
    "source",
    (
        "import json\n",
        "import copy\nx = copy.deepcopy(y)\n",
        "import textwrap\nS = textwrap.dedent('  a')\n",
        "import ast\nast.literal_eval('1')\n",
        "import unittest\nfrom unittest import mock\n",
        "import inspect\nimport pickle\nimport requests\n",
        "class C:\n    def to_dict(self):\n        return dict(self.__dict__)\n",
        "names = dir(obj)\nmodel.eval()\n",
        "def __getattr__(name):\n    raise AttributeError(name)\n",
        "import os\nos.environ['TZ'] = 'UTC'\nos.environ.setdefault('A', 'x')\n",
        "def make_forked_copy():\n    pass\n\n\ntrace_id = 1\n",
        "MSG = 'run it with subprocess'\nSUPPORTED = ['python3', 'pypy']\n",
        "SCRIPT = '#!/bin/sh\\necho hi'\nERR = 'file system is read-only'\n",
        "import sys\nm = sys.modules\nimport sys as s\n",
        "import concurrent.futures\nconcurrent.futures.ThreadPoolExecutor()\n",
        "import os\nfd = os.open('x', os.O_RDONLY)\n",
        "import logging\nlog = logging.getLogger(__name__)\n",
        "def t(monkeypatch):\n    monkeypatch.setattr('json.dumps', f)\n",
    ),
)
def test_ordinary_code_is_not_a_launcher(source):
    assert not _flag(source)


# Family E: tampering with the exempt call itself.
@pytest.mark.parametrize(
    "source",
    (
        f"{SP}subprocess.run(['git', 'submodule', 'foreach', 'python x.py'])\n",
        f"{SP}subprocess.run(['git', 'status'], executable='python')\n",
        f"{SP}subprocess.run(['git', 'status'], env={{'PATH': 'pkg'}})\n",
        f"{SP}subprocess.run(['git', 'status'], **kw)\n",
        f"{SP}subprocess.run(['git', cmd])\n",
        f"{SP}subprocess.run(['git', *args])\n",
        f"{SP}subprocess.run(['echo', cmd])\n",
        f"{SP}subprocess.run(['echo', 'x'], preexec_fn=f)\n",
        f"{SP}subprocess.run(argv)\n",
        f"{SP}subprocess.run(['echo', 'x'], env={{}})\n",
        f"{SP}subprocess.run(['echo', 'x'], shell=True)\n",
    ),
)
def test_tampered_exempt_calls_are_launchers(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        f"{SP}subprocess.run(['echo', 'x'], check=True, stdout=subprocess.PIPE)\n",
        f"{SP}subprocess.run(['ls'], check=True, cwd='r', timeout=5)\n",
    ),
)
def test_honest_plain_program_calls_are_not_launchers(source):
    assert not _flag(source)


# main's own launcher table stays flagged (the new head refuses at least what main refuses).
@pytest.mark.parametrize(
    "call",
    (
        "subprocess.run",
        "subprocess.call",
        "subprocess.check_call",
        "subprocess.check_output",
        "subprocess.Popen",
        "os.system",
        "os.popen",
        "os.posix_spawn",
        "os.execv",
        "os.execlpe",
        "runpy.run_module",
    ),
)
def test_main_launcher_table_still_flags_python(call):
    module = call.split(".", 1)[0]
    assert _flag(f"import {module}\n{call}(['python', 'x.py'])\n")
    assert _flag(f"import {module}\n{call}(argv)\n")


# Gate level: the Issue's counterexample and its cross-file variants, on a real git tree.
BASE = {"pkg/__init__.py": "", "pkg/json.py": "BASE = 0\n"}


@pytest.mark.parametrize(
    "files",
    (
        {"tests/test_x.py": f"{SP}subprocess.run(['sh', '-c', 'cd pkg && python -c 1'])\n"},
        {"tests/test_x.py": "import os\nos.system('cd pkg && python -c 1')\n"},
        {"tests/test_x.py": "import asyncio\nasyncio.create_subprocess_exec('sh')\n"},
        {
            "tests/helper.py": f"{SP}go = subprocess.run\n",
            "tests/test_x.py": "from tests.helper import *\ngo(['env', 'python3'])\n",
        },
        {"tests/test_x.py": "import multiprocessing as mp\nmp.Pool(1).map(abs, [1])\n"},
        {"tests/test_x.py": "from concurrent.futures import ProcessPoolExecutor as P\nP()\n"},
    ),
)
def test_modified_package_stdlib_member_is_refused_under_any_launcher(tmp_path, files):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, BASE, {"pkg/json.py": BODY, **files})


@pytest.mark.parametrize(
    "files",
    (
        {},
        {"tests/test_x.py": "import json, copy, textwrap\nimport ast\nast.literal_eval('1')\n"},
        {"tests/test_x.py": "import unittest\nimport inspect\nclass C:\n    d = dir()\n"},
        {"tests/test_x.py": "import os\nos.path.join('a', 'b')\n"},
        {"tests/test_x.py": "import pkg\nimport pytest\n"},
    ),
)
def test_modified_package_stdlib_member_passes_without_launcher(tmp_path, files):
    assert _gate(tmp_path, BASE, {"pkg/json.py": BODY, **files}) == ""

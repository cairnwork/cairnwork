"""#2095: launcher detection fails closed. Any process-spawn, code-execution, import-hook or
environment reach in the candidate or test tree sets the launcher flag; only a direct
``subprocess`` call whose argv is all literals naming a plain program (not ``git``, whose hooks
and config run commands) is exempt. Each route family has must-block and must-pass cases."""

import ast

import pytest

from cairnwork.candidate_launch_scan import has_launcher, own_modules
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
        "['./git', 'status']",
        "['/tmp/git', 'status']",
        "['make', 'test']",
        "['git', 'status']",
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
        "import webbrowser\nwebbrowser.open('x')\n",
        "import ctypes\nctypes.CDLL(None).system(b'sh')\n",
        "import sys\nprint(sys.executable)\n",
        "import runpy\nrunpy.run_path('pkg/x.py')\n",
        "def test_x(pytester):\n    pytester.runpytest_subprocess()\n",
        "import socketserver\nclass S(socketserver.ForkingMixIn):\n    pass\n",
        "import _winapi\n_winapi.CreateProcess(None, 'x', None, None, 0, 0, None, None, None)\n",
        "import pydoc\npydoc.pager('text')\n",
        "import doctest\ndoctest.testfile('notes.txt')\n",
        "import trace\ntrace.Trace().run(code)\n",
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


# Family D: spawn reached without spelling a direct call (aliases, values, resolvers, reflection).
@pytest.mark.parametrize(
    "source",
    (
        "import subprocess as s\ns.run(['git', 'status'])\n",
        "from subprocess import run\nrun(['git', 'status'])\n",
        "from subprocess import run as r\nr(['sh'])\n",
        f"{SP}r = subprocess.run\nr(['sh'])\n",
        f"import functools\n{SP}functools.partial(subprocess.run, ['sh'])()\n",
        "import importlib\nimportlib.import_module('subprocess').run(['sh'])\n",
        "__import__('subprocess').run(['sh'])\n",
        "import pydoc\npydoc.locate('os.system')('sh')\n",
        "import operator, os\noperator.attrgetter('system')(os)('sh')\n",
        "import os\ngetattr(os, 'sys' + 'tem')('sh')\n",
        "import os\nname = 'x'\ngetattr(os, name)('sh')\n",
        "import importlib\nm = 'o' + 's'\nimportlib.import_module(m)\n",
        "import os\nvars(os)['x']('sh')\n",
        "import os\nos.__dict__['x']('sh')\n",
        "exec(code)\n",
        "eval(expr)\n",
        "f = eval\n",
        "().__class__.__base__.__subclasses__()\n",
        "class C:\n    def subprocess(self):\n        pass\n",
        f"{SP}def f(subprocess):\n    subprocess.run(['git', 'status'])\n",
        f"{SP}subprocess = object()\nsubprocess.run(['git', 'status'])\n",
        "import pickle\npickle.loads(blob)\n",
        "import pkgutil\npkgutil.resolve_name(a + b)\n",
        "import typing\ntyping.ForwardRef(a + b)\n",
        "import gc\n[o for o in gc.get_objects() if getattr(o, '__name__', '') == n]\n",
        "import types\ntypes.FunctionType(c, {})\n",
        "import sys\nsys.meta_path.insert(0, Finder())\n",
        "import site\nsite.addsitedir('pkg')\n",
        "open('x.pth', 'w').write(line)\n",
    ),
)
def test_indirect_spawn_reach_is_a_launcher(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        "import importlib\nimportlib.import_module('json')\n",
        "class A:\n    x = 1\n\ngetattr(A, 'x')\n",
        "import re\nre.compile('a+')\n",
        "def run(x):\n    return x\n\nrun(1)\n",
        'def f():\n    """Runs a subprocess for docs only."""\n    return 1\n',
        "from .trace import ok\n\n\ndef f():\n    return ok()\n",
    ),
)
def test_benign_reflection_and_names_are_not_launchers(source):
    assert not _flag(source)


# Family F: the allowlist. Unlisted imports, hub modules beyond their listed attributes and code
# runners under any spelling count, without naming each library or call.
@pytest.mark.parametrize(
    "source",
    (
        "import anyio\n",
        "import tkinter\ntkinter.Tcl().eval(cmd)\n",
        "import imp\n",
        "from unittest import mock\n",
        "import logging.config\n",
        "import sys\nm = sys.modules\n",
        "import sys as s\n",
        "from sys import *\n",
        "import os\nf(os)\n",
        "import importlib\nimportlib.util.spec_from_file_location('a', p)\n",
        "import importlib\nimportlib.import_module('requests')\n",
        "import pathlib\npathlib.os\n",
        "from pathlib import os\n",
        "x = print.__self__\n",
        "x.eval(code)\n",
        "import typing\ntyping.get_type_hints(f)\n",
        "pytest_plugins = ['pkg.plugin']\n",
        "help(obj)\n",
        "import importlib\nimportlib.import_module('sys').modules\n",
        "import pytest\npytest.importorskip('sys').modules\n",
        "import concurrent.futures as cf\ncf.__getattr__(n)\n",
        "import pytest\npytest.main(['-p', 'x'])\n",
        "def pytest_configure(config):\n    config.pluginmanager.import_plugin(n)\n",
        "def t(request):\n    request.getfixturevalue(n)\n",
        "def t(monkeypatch):\n    monkeypatch.setattr(n + '.x', 1)\n",
        "def t(monkeypatch):\n    monkeypatch.setattr('badmod.x', 1)\n",
        "import shutil\nshutil.copy('a', 'b.p' + 'th')\n",
    ),
)
def test_outside_the_allowlist_is_a_launcher(source):
    assert _flag(source)


@pytest.mark.parametrize(
    "source",
    (
        "import os\nfd = os.open('x', os.O_RDONLY)\n",
        "import re\nP = re.compile('a+')\n",
        "import sys\nNEW = sys.version_info >= (3, 11)\n",
        "import logging\nlog = logging.getLogger(__name__)\n",
        "from collections.abc import Mapping\nimport json\n",
        "def t(monkeypatch):\n    monkeypatch.setattr(obj, 'x', 1)\n",
        "def t(monkeypatch):\n    monkeypatch.setattr('json.dumps', f)\n",
        "import pytest\n\n\n@pytest.mark.parametrize('a', [1])\ndef test_a(a):\n"
        "    assert a == pytest.approx(1)\n",
    ),
)
def test_allowlisted_modules_and_hub_attributes_are_not_launchers(source):
    assert not _flag(source)


def test_own_modules_pass_and_namespace_dirs_do_not():
    own = own_modules(["src/pkg/__init__.py", "tool.py", "ns/x.py", "tests/helper.py"])
    assert own == {"pkg", "tool"}
    for source in (
        "import pkg.mod\nfrom pkg import x\n",
        "import importlib\nimportlib.import_module('tool')\n",
    ):
        assert not has_launcher(ast.parse(source), own)
    for source in (
        "import ns.x\n",
        "from helper import go\n",
        "import pkg as p\np.go()\nimport anyio\n",
    ):
        assert has_launcher(ast.parse(source), own)


# Family E: tampering with the exempt call itself.
@pytest.mark.parametrize(
    "source",
    (
        f"{SP}subprocess.run(['git', '-c', 'core.hooksPath=pkg', 'commit'])\n",
        f"{SP}subprocess.run(['git', 'config', 'core.hooksPath', 'pkg'])\n",
        f"{SP}subprocess.run(['git', 'submodule', 'foreach', 'python x.py'])\n",
        f"{SP}subprocess.run(['git', 'status'], executable='python')\n",
        f"{SP}subprocess.run(['git', 'status'], env={{'PATH': 'pkg'}})\n",
        f"{SP}subprocess.run(['git', 'status'], **kw)\n",
        f"{SP}subprocess.run(['git', cmd])\n",
        f"{SP}subprocess.run(['git', *args])\n",
        f"{SP}subprocess.run(argv)\n",
        f"import os\n{SP}os.environ['PATH'] = 'pkg'\nsubprocess.run(['git', 'status'])\n",
        f"{SP}def test_x(monkeypatch):\n"
        "    monkeypatch.setenv('GIT_EXTERNAL_DIFF', 'x')\n"
        "    subprocess.run(['git', 'diff'])\n",
        f"{SP}open('.git/hooks/pre-commit', 'w').write(hook)\n"
        "subprocess.run(['git', 'commit', '-m', 'x'])\n",
        f"{SP}open('.git/config', 'a').write(cfg)\nsubprocess.run(['git', 'status'])\n",
        f"{SP}subprocess.run(['echo', 'x'], env={{}})\n",
        f"{SP}subprocess.run(['echo', 'x'], shell=True)\n",
        "import os\nos.environ['HOME'] = '/x'\n",
        "import os\ne = os.environ\ne['PATH'] = 'pkg'\n",
        "import os\nos.environ.setdefault('PATH', 'pkg')\n",
        "import os\nos.putenv('PATH', p)\n",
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
        {
            "tests/helper.py": f"import os\n{SP}os.environ['PATH'] = 'pkg'\n",
            "tests/test_x.py": f"{SP}subprocess.run(['echo', 'x'])\n",
        },
        {"tests/test_x.py": f"{SP}subprocess.run(['git', 'status'])\n"},
        {"tests/test_x.py": "import anyio\n"},
        {"tests/test_x.py": "import sys\nsys.modules['json']\n"},
    ),
)
def test_modified_package_stdlib_member_is_refused_under_any_launcher(tmp_path, files):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, BASE, {"pkg/json.py": BODY, **files})


@pytest.mark.parametrize(
    "files",
    (
        {},
        {"tests/test_x.py": f"{SP}subprocess.run(['ls'], check=True)\n"},
        {"tests/test_x.py": "import os\nos.path.join('a', 'b')\n"},
        {"tests/test_x.py": "import pkg\nimport pytest\n"},
    ),
)
def test_modified_package_stdlib_member_passes_without_launcher(tmp_path, files):
    assert _gate(tmp_path, BASE, {"pkg/json.py": BODY, **files}) == ""

"""#2095 residual shapes: the scanner fails closed when it cannot tell. Alias tables are unions
across scopes and candidate files; foreign-function loaders, module values, star imports, stdlib
spawners, unread symlink sources and cheap argv spellings all count as launch capability."""

import ast

import pytest

from cairnwork.candidate_launch_modules import launcher_in_files


def _flag(**files: str) -> bool:
    return launcher_in_files(
        {
            n.replace("__", "/").replace("INIT", "__init__") + ".py": ast.parse(s)
            for n, s in files.items()
        }
    )


def _one(source: str) -> bool:
    return _flag(tests__test_x=source)


RUN = "(['python', 'x.py'])\n"


# 1. one alias table must not let a nested rebind hide a top-level launcher alias
@pytest.mark.parametrize("mod, call", (("subprocess", "run" + RUN), ("os", "system('python x')\n")))
def test_nested_rebind_does_not_hide_top_level_alias(mod, call):
    assert _one(f"import {mod} as m\nm.{call}def f():\n    import json as m\n")


# 2. foreign-function loaders
@pytest.mark.parametrize(
    "source",
    (
        "import ctypes\nctypes.CDLL(None).system(b'x')\n",
        "import ctypes\nctypes.cdll.LoadLibrary('libc.so.6')\n",
        "from ctypes import CDLL\nCDLL(None).fork()\n",
        "import cffi\ncffi.FFI().dlopen(None)\n",
        "import _ctypes\n",
        "import ctypes.util\n",
    ),
)
def test_foreign_function_loaders_are_launch_capability(source):
    assert _one(source)


# 3. module aliases re-exported across candidate files
@pytest.mark.parametrize(
    "files",
    (
        {"helper": "import subprocess as s\n", "tests__t": "from helper import s\ns.run" + RUN},
        {"helper": "import subprocess\n", "tests__t": "from helper import *\nsubprocess.run" + RUN},
        {"helper": "import subprocess as s\n", "tests__t": "import helper\nhelper.s.run" + RUN},
        {"helper": "import os as o\n", "tests__t": "from helper import o\no.system('python x')\n"},
        {"helper": "import os as o\n", "tests__t": "import helper\nhelper.o.execv('/x', [])\n"},
        {
            "helper": "import os as o\n",
            "tests__t": "from helper import o\no.spawnv(o.P_WAIT, '/x', [])\n",
        },
        {"pkgx__INIT": "import subprocess as s\n", "tests__t": "from pkgx import s\ns.run" + RUN},
        {
            "pkgx__INIT": "from .h import *\n",
            "pkgx__h": "import subprocess\n__all__ = ['subprocess']\n",
            "tests__t": "from pkgx import *\nsubprocess.run" + RUN,
        },
        {
            "pkgx__INIT": "from .h import *\n",
            "pkgx__h": "import os as o\n__all__ = names()\n",
            "tests__t": "from pkgx import *\no.system('x')\n",
        },
        {"tests__helper": "import os as o\n", "tests__t": "from .helper import o\no.system('x')\n"},
        {
            "h1": "import subprocess as s\n",
            "h2": "from h1 import s\n",
            "t": "from h2 import s\ns.run" + RUN,
        },
        {"helper": "import multiprocessing as mp\n", "t": "from helper import mp\nmp.Pool(2)\n"},
        {
            "helper": "import asyncio\n",
            "t": "from helper import asyncio as a\na.create_subprocess_exec('sh')\n",
        },
        {"pkgx__INIT": "import os as o\n", "t": "import pkgx\npkgx.o.system('x')\n"},
    ),
)
def test_cross_file_module_alias_is_followed(files):
    assert _flag(**files)


def test_cross_file_unrelated_helper_is_not_a_launcher():
    assert not _flag(helper="import json as s\n", t="from helper import s\ns.dumps(1)\n")


# 4. in-file module aliasing and value use
@pytest.mark.parametrize(
    "source",
    (
        "import subprocess\ns = subprocess\ns.run" + RUN,
        "import os\no = os\no.system('x')\n",
        "import subprocess\n(m := subprocess).run" + RUN,
        "import subprocess\nfor m in (subprocess,):\n    m.run" + RUN,
        "import subprocess\na, b = subprocess, 1\n",
        "import os\ndef go(m):\n    m.system('x')\ngo(os)\n",
        "class C:\n    import subprocess as s\nC.s.run" + RUN,
        "class C:\n    import os as o\nC.o.system('x')\n",
        "import subprocess\nsubprocess.os.system('x')\n",
        "import os.path as osp\nosp.os.system('x')\n",
        "import os\nos.path.os.system('x')\n",
        "import sys\nsys.modules['subprocess'].run" + RUN,
        "import sys\nsys.modules['os'].system('x')\n",
        "import os\nvars(os)['system']('x')\n",
        "import subprocess\nsubprocess.__dict__['run']\n",
        "import os, operator\noperator.attrgetter('system')(os)('x')\n",
        "import subprocess\ngetattr(subprocess, name)\n",
        "import os\ngetattr(os, 'sys' + 'tem')('x')\n",
    ),
)
def test_module_aliasing_and_value_use_is_a_launcher(source):
    assert _one(source)


@pytest.mark.parametrize(
    "source",
    (
        "import os\nos.getcwd()\nos.path.join('a', 'b')\n",
        "import os\nx = os.environ.get('A')\n",
        "import os\ngetattr(os, 'getcwd')()\n",
        "import os\nmonkeypatch.setattr(os, 'getcwd', f)\n",
        "import json as m\nm.dumps(1)\n",
        "import sys\nsys.modules.get(name)\n",
    ),
)
def test_ordinary_os_use_is_not_a_launcher(source):
    assert not _one(source)


# 5. star imports and the private spawn module
@pytest.mark.parametrize(
    "module",
    (
        "subprocess",
        "os",
        "pty",
        "multiprocessing",
        "concurrent.futures",
        "asyncio",
        "asyncio.subprocess",
        "_posixsubprocess",
    ),
)
def test_star_import_from_launcher_module_is_a_launcher(module):
    assert _one(f"from {module} import *\n")


def test_posixsubprocess_import_is_a_launcher():
    assert _one("import _posixsubprocess\n")
    assert _one("from _posixsubprocess import fork_exec\n")


@pytest.mark.parametrize(
    "source",
    (
        "import concurrent.futures as cf\ngetattr(cf, 'Proc' + 'essPoolExecutor')\n",
        "import asyncio\ngetattr(asyncio, 'create_subprocess_exec')\n",
    ),
)
def test_getattr_on_more_launcher_modules(source):
    assert _one(source)


# 6. stdlib spawners
@pytest.mark.parametrize(
    "source",
    (
        "import venv\nvenv.create('d', with_pip=True)\n",
        "from venv import EnvBuilder\nEnvBuilder(with_pip=True)\n",
        "import http.server\nclass H(http.server.CGIHTTPRequestHandler):\n    pass\n",
        "from http.server import CGIHTTPRequestHandler\n",
        "import compileall\ncompileall.compile_dir('d', workers=0)\n",
        "import compileall\ncompileall.compile_path(workers=4)\n",
        "import socketserver\nsocketserver.ForkingTCPServer\n",
        "from socketserver import ForkingMixIn\n",
        "import socketserver\nclass S(socketserver.ForkingUDPServer):\n    pass\n",
        "import distutils.spawn\ndistutils.spawn.spawn(['x'])\n",
        "from distutils import spawn\nspawn.spawn(['x'])\n",
        "import pydoc\npydoc.pipepager('t', 'cat')\n",
        "import pydoc\npydoc.pager('t')\n",
        "import ensurepip\nensurepip.bootstrap()\n",
    ),
)
def test_stdlib_spawners_are_launchers(source):
    assert _one(source)


def test_compileall_single_worker_and_plain_socketserver_pass():
    assert not _one("import compileall\ncompileall.compile_dir('d', workers=1)\n")
    assert not _one("import socketserver\nsocketserver.TCPServer\n")


# 8. cheap argv shapes
@pytest.mark.parametrize(
    "argv",
    (
        "['python3.13td', 'x.py']",
        "['python3-dbg', 'x.py']",
        "['git', '--exec=python3', 'x']",
        "['git', '-c', 'alias.x=!python3 x', 'x']",
        "['git', 'submodule', 'foreach', 'sh -c \"python x\"']",
        "['arch', '-arm64', 'pytest']",
        "['caffeinate', 'tox']",
        "['pyenv', 'exec', 'pytest']",
        "['find', '.', '-exec', 'ls', '{}', ';']",
        "['xargs', 'ls']",
        "['jupyter', 'nbconvert', '--execute', 'n.ipynb']",
        "['nice', '-n', '5', 'ls']",
        "['timeout', '5', 'ls']",
        "['ls', '&&', 'python3', 'x.py']",
        "['git', 'foo', 'bash', '-c', 'x']",
    ),
)
def test_cheap_argv_shapes_are_launchers(argv):
    assert _one(f"import subprocess\nsubprocess.run({argv})\n")


def test_plain_literal_argv_still_passes():
    assert not _one("import subprocess\nsubprocess.run(['git', 'status'], check=True)\n")
    assert not _one("import subprocess\nsubprocess.run(['echo', 'hi'])\n")


# 4. relative imports named like a stdlib launcher are refused as on main, with no such source
@pytest.mark.parametrize(
    "source",
    (
        "from .subprocess import run\nrun(['python', '-c', 'pass'])\n",
        "from .subprocess import run as r\nr(['python', '-c', 'pass'])\n",
    ),
)
def test_relative_stdlib_named_import_without_source_is_a_launcher(source):
    assert _flag(pkg__INIT="", pkg__t=source)

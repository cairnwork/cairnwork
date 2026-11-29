"""#1948 (ST1, ST3): the ``loose`` answer of the stdlib-name check reads syntax, not words.

An honest edit of ``pkg/types.py`` (or a new one) in a directory with ``__init__.py`` used to be
refused only because another Python file in the tree held a comment such as ``# uses
subprocess``. The cases below pin what now passes and, family-wide, what is still refused: a
stdlib-named file in the repository root or in a directory without ``__init__.py``, a directory a
``pythonpath`` setting names, a path write in any shape in the same patch, ``.pth`` and startup
files. Every case builds a real git tree and runs the real gate."""

import pytest

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.sys_path_names import HELD
from tests.test_candidate_stdlib_root_1829 import BODY, TEST, _gate

BASE = {"tests/test_a.py": TEST, "pkg/__init__.py": "", "pkg/m.py": BODY}
MODIFIED = BODY + "Y = 2\n"


def _case(kind: str, name: str = "types", extra: dict | None = None):
    """(base files, candidate change) for an ADD or a MODIFY of ``pkg/<name>.py``."""
    path = f"pkg/{name}.py"
    if kind == "ADD":
        return {**BASE, **(extra or {})}, {path: BODY}
    return {**BASE, path: BODY, **(extra or {})}, {path: MODIFIED}


# honest edits that must now pass: the only other signal in the tree is not a path write (ST1, ST3)
HONEST_ELSEWHERE = [
    pytest.param("# uses subprocess\n", id="comment-subprocess"),
    pytest.param("# set PYTHONPATH and sys.path by hand? no\nX = 1\n", id="comment-path-words"),
    pytest.param('"""Run it with PYTHONPATH=. and sys.path in mind."""\n', id="docstring-words"),
    pytest.param("def f(o):\n    return getattr(o, 'x', None)\n", id="getattr"),
    pytest.param("import sys\nprint(sys.argv, sys.version_info)\n", id="sys-safe-attributes"),
    pytest.param("import os\nHOME = os.environ.get('HOME')\nB = 'HOME' in os.environ\n", id="env"),
    pytest.param("import os\nHOME = os.environ['HOME']\nE = dict(os.environ)\n", id="env-read"),
    pytest.param(
        "import os\nP = os.path.join('a', 'b')\nos.makedirs(P)\nos.getcwd()\n", id="os-path"
    ),
    pytest.param("X = 'discovered %d'\n", id="string"),
    pytest.param("S = 'use pytest_plugins, __path__ or os.system here'\n", id="string-names"),
    pytest.param("import re\nP = re.compile('x')\n", id="re-compile"),
    pytest.param("# note: this used to call subprocess\n", id="comment-used-to-call"),
    pytest.param("def f(m):\n    return m.main(), m.discovered\n", id="main-on-other-object"),
    pytest.param(
        "from app import config, types\nfrom . import util\nX = config.x\n", id="from-own"
    ),
    pytest.param("from os import path\nfrom sys import argv\nP = path.join('a')\n", id="from-os"),
]


@pytest.mark.parametrize("other", HONEST_ELSEWHERE)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("name", ["types", "parser"])
def test_package_file_passes_when_the_tree_has_no_path_write(tmp_path, kind, name, other):
    base, cand = _case(kind, name, {"tools/run.py": other})
    assert _gate(tmp_path, base, cand) == ""


# ST1 and ST3 exactly as the issue words them
def test_st1_modify_types_with_comment_elsewhere(tmp_path):
    base, cand = _case("MODIFY", "types", {"tools/run.py": "# uses subprocess\n"})
    assert _gate(tmp_path, base, cand) == ""


def test_st3_add_types_with_comment_elsewhere(tmp_path):
    base, cand = _case("ADD", "types", {"tools/run.py": "# uses subprocess\n"})
    assert _gate(tmp_path, base, cand) == ""


# must stay refused: ST2 (root) and ST4 (no marker), ADD and MODIFY, with or without a comment
@pytest.mark.parametrize("extra", [{}, {"tools/run.py": "# uses subprocess\n"}], ids=["bare", "c"])
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize(
    "path",
    [
        pytest.param("parser.py", id="st2-root-parser"),
        pytest.param("types.py", id="st2-root-types"),
        pytest.param("docs/code.py", id="st4-dir-without-init"),
        pytest.param("tests/queue.py", id="dir-without-init"),
        pytest.param("PARSER.py", id="root-case"),
    ],
)
def test_root_and_unmarked_directories_stay_refused(tmp_path, path, kind, extra):
    base = {**BASE, **extra}
    if kind == "MODIFY":
        base[path] = BODY
        cand = {path: MODIFIED}
    else:
        cand = {path: BODY}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


CONFIGS = [
    pytest.param("pytest.ini", "[pytest]\npythonpath = pkg\n", id="ini"),
    pytest.param("pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['pkg']\n", id="toml"),
    pytest.param("pytest.ini", "[pytest]\naddopts = -o pythonpath=pkg\n", id="override"),
    pytest.param("pytest.ini", "[pytest]\nbroken", id="unparsable"),
]


@pytest.mark.parametrize(("name", "cfg"), CONFIGS)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_pythonpath_directory_stays_refused(tmp_path, kind, name, cfg):
    base, cand = _case(kind, "types", {name: cfg, "tools/run.py": "# uses subprocess\n"})
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# a path write in a file the same patch adds or changes, in every shape, with a stdlib-named file
WRITES = [
    pytest.param("import sys\nsys.path.insert(0, 'x')\n", id="sys-path-insert"),
    pytest.param("import sys\nsys.path.append('x')\n", id="sys-path-append"),
    pytest.param("import sys\nsys.path = ['x']\n", id="sys-path-assign"),
    pytest.param("import sys\nsys.path[:] = []\n", id="sys-path-slice"),
    pytest.param("import sys\nsys.path += ['x']\n", id="sys-path-augassign"),
    pytest.param("import sys as s\ns.path.insert(0, 'x')\n", id="import-sys-as"),
    pytest.param("from sys import path\npath.insert(0, 'x')\n", id="from-sys-import-path"),
    pytest.param("from sys import path as p\np.append('x')\n", id="from-sys-import-as"),
    pytest.param("from sys import *\n", id="from-sys-star"),
    pytest.param("from os import sys\nsys.path.insert(0, 'x')\n", id="from-os-import-sys"),
    pytest.param("import os\nos.sys.path.insert(0, 'x')\n", id="os-dot-sys"),
    pytest.param("import sys\nvars(sys)['path'].append('x')\n", id="vars-sys"),
    pytest.param("import sys\nm = sys\nm.path.append('x')\n", id="sys-alias-name"),
    pytest.param("import sys\nsys.modules['x'] = object()\n", id="sys-modules"),
    pytest.param("import sys\nsys.meta_path.insert(0, object())\n", id="meta-path"),
    pytest.param("import os\nos.environ['PYTHONPATH'] = 'x'\n", id="environ-store"),
    pytest.param("import os as o\no.environ['PYTHONPATH'] = 'x'\n", id="environ-store-alias"),
    pytest.param("import os\nos.environ.update({'PYTHONPATH': 'x'})\n", id="environ-update"),
    pytest.param("import os\nos.environ.setdefault('PYTHONPATH', 'x')\n", id="environ-setdefault"),
    pytest.param("import os\nos.environ[k] = v\n", id="environ-dynamic-key"),
    pytest.param("import os\nos.putenv('PYTHONPATH', 'x')\n", id="putenv"),
    pytest.param("from os import environ\nenviron['PYTHONPATH'] = 'x'\n", id="from-os-environ"),
    pytest.param("open('x.pth', 'w').write('/y')\n", id="pth-write"),
    pytest.param("from pathlib import Path\nPath('a.pth').write_text('/y')\n", id="pth-pathlib"),
    pytest.param("import site\nsite.addsitedir('x')\n", id="site-addsitedir"),
    pytest.param("def t(monkeypatch):\n    monkeypatch.syspath_prepend('x')\n", id="syspath"),
    pytest.param("import importlib\nimportlib.import_module('x')\n", id="importlib"),
    pytest.param("__import__('sys').path.append('x')\n", id="dunder-import"),
    pytest.param("exec('import sys; sys.path.append(1)')\n", id="exec"),
    pytest.param("import runpy\nrunpy.run_path('x')\n", id="runpy"),
    pytest.param("pytest_plugins = ['x']\n", id="pytest-plugins"),
    pytest.param("pytest_plugins.append('x')\n", id="pytest-plugins-append"),
    pytest.param("__path__ = ['x']\n", id="dunder-path-assign"),
    pytest.param("__path__.append('x')\n", id="dunder-path-append"),
    pytest.param("def f(spec):\n    spec.submodule_search_locations.append('x')\n", id="ssl"),
    pytest.param("def f(spec):\n    spec.submodule_search_locations = ['x']\n", id="ssl-assign"),
    pytest.param("import os\nos.system('x')\n", id="os-system"),
    pytest.param("import os\nos.popen('x')\n", id="os-popen"),
    pytest.param("import os\nos.execv('p', ['p'])\n", id="os-execv"),
    pytest.param("import os\nos.spawnl(0, 'p')\n", id="os-spawnl"),
    pytest.param("import os\nos.posix_spawn('p', ['p'], {})\n", id="os-posix-spawn"),
    pytest.param("import os as o\no.system('x')\n", id="os-alias-system"),
    pytest.param("from os import system\nsystem('x')\n", id="from-os-system"),
    pytest.param("from os import execv\nexecv('p', ['p'])\n", id="from-os-execv"),
    pytest.param("from anyio import run_process\n", id="from-anyio-run-process"),
    pytest.param("import trio\ntrio.run_process(['x'])\n", id="trio-run-process"),
    pytest.param("import trio\ntrio.open_process(['x'])\n", id="trio-open-process"),
    pytest.param("import os\no = os\no.environ['PYTHONPATH'] = 'x'\n", id="os-assign-alias"),
    pytest.param("import os\no = os\no.environ[k] = v\n", id="os-assign-alias-dynamic"),
    pytest.param("import os\nf(os)\n", id="os-as-argument"),
    pytest.param("import builtins\nbuiltins.exec('x')\n", id="builtins-exec"),
    pytest.param("import builtins\nbuiltins.eval('x')\n", id="builtins-eval"),
    pytest.param("import builtins as b\nb.exec('x')\n", id="builtins-alias"),
    pytest.param("from builtins import exec\n", id="from-builtins"),
    pytest.param(
        "import unittest\nunittest.defaultTestLoader.discover('pkg', top_level_dir='pkg')\n",
        id="discover-default-loader",
    ),
    pytest.param(
        "import unittest\nunittest.TestLoader().discover('pkg', top_level_dir='pkg')\n",
        id="discover-loader",
    ),
    pytest.param(
        "def f(loader):\n    loader.discover('pkg', None, 'pkg')\n", id="discover-positional"
    ),
    pytest.param(
        "def f(loader):\n    loader.loadTests(top_level_dir='pkg')\n", id="top-level-dir-keyword"
    ),
    pytest.param(
        "import unittest\nunittest.main(module=None, argv=['x', 'discover', '-t', 'pkg'])\n",
        id="unittest-main-discover",
    ),
    pytest.param(
        "import unittest\nunittest.TestProgram(argv=['x', 'discover', '-t', 'pkg'])\n",
        id="unittest-testprogram",
    ),
    pytest.param(
        "from unittest import main\nmain(argv=['x', 'discover', '-t', 'pkg'])\n",
        id="from-unittest-main",
    ),
    pytest.param(
        "import unittest as u\nu.main(argv=['x', 'discover', '-t', 'pkg'])\n",
        id="unittest-alias-main",
    ),
    pytest.param(
        "import pytest\npytest.main(['-c', 'pkg/ci.ini', 'tests'])\n", id="pytest-main-config"
    ),
    pytest.param("from pytest import main\nmain(['-c', 'pkg/ci.ini'])\n", id="from-pytest-main"),
    pytest.param(
        "import subprocess\nsubprocess.run(['python3', 'pkg/tool.py'], check=True)\n",
        id="subprocess-run",
    ),
    pytest.param("import subprocess\nsubprocess.run(['ls'], check=True)\n", id="subprocess-run-ls"),
    pytest.param(
        "import subprocess as sp\nsp.Popen(['python3', 'pkg/tool.py'])\n", id="subprocess-alias"
    ),
    pytest.param(
        "from subprocess import check_output\ncheck_output(['python3', 'pkg/tool.py'])\n",
        id="from-subprocess",
    ),
    pytest.param("import os\nos.system('python3 pkg/tool.py')\n", id="os-system-tool"),
    pytest.param(
        "import os\nos.execvp('python3', ['python3', 'pkg/tool.py'])\n", id="os-execvp-tool"
    ),
    pytest.param(
        "import asyncio\nasyncio.run(asyncio.create_subprocess_exec('python3', 'pkg/tool.py'))\n",
        id="asyncio-exec",
    ),
    pytest.param(
        "import asyncio\nasyncio.create_subprocess_shell('python3 pkg/tool.py')\n",
        id="asyncio-shell",
    ),
    pytest.param("from asyncio import create_subprocess_exec\n", id="from-asyncio-exec"),
    pytest.param("import pty\npty.spawn(['python3', 'pkg/tool.py'])\n", id="pty-spawn"),
    pytest.param(
        "import multiprocessing\nmultiprocessing.Process(target=f).start()\n", id="multiprocessing"
    ),
    pytest.param("from os import environ\nenviron[k] = v\n", id="from-os-environ-dynamic"),
    pytest.param("import os\ngetattr(os, 'sys').path.append(1)\n", id="getattr-os-sys"),
    pytest.param("def f(m):\n    getattr(m, 'sys').path.append(1)\n", id="getattr-sys-name-only"),
    pytest.param("def f(:\n    import sys\n    sys.path.insert(0, 'x')\n", id="unparsable"),
    pytest.param("\xff\xfe bad\n", id="non-ascii"),
]


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("helper_kind", ["ADD", "MODIFY"])
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_path_write_in_the_same_patch_stays_refused(tmp_path, kind, helper_kind, write):
    base, cand = _case(kind, "types")
    if helper_kind == "MODIFY":
        base["pkg/helper.py"] = BODY
    cand["pkg/helper.py"] = BODY + write
    reason = _gate(tmp_path, base, cand)
    # a changed file that cannot be read is refused earlier, as UNREADABLE_CHANGE
    assert reason.startswith(("CANDIDATE_SYS_PATH_MUTATION", "UNREADABLE_CHANGE"))


@pytest.mark.parametrize(
    "helper",
    ["conftest.py", "tests/conftest.py", "sitecustomize.py", "usercustomize.py", "setup.py"]
    + ["tools/setup.py", "pkg/__init__.py"],
)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_path_write_in_conftest_startup_or_setup_file_stays_refused(tmp_path, kind, helper):
    base, cand = _case(kind, "types")
    cand[helper] = "import sys\nsys.path.insert(0, 'x')\n"
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("path_file", ["x.pth", "site/x.pth", "pkg/x.pth"])
def test_pth_file_in_the_same_patch_stays_refused(tmp_path, kind, path_file):
    base, cand = _case(kind, "types")
    cand[path_file] = "pkg\n"
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# a path write or a startup file already in the tree keeps the package exemption off (#1829)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({"tools/run.py": "import sys\nsys.path.append('.')\n"}, id="base-path-edit"),
        pytest.param({"tools/run.py": "import sys as s\ns.path.append('.')\n"}, id="base-alias"),
        pytest.param({"tools/run.py": "from sys import path\npath.append('.')\n"}, id="base-from"),
        pytest.param({"conftest.py": "import os\nos.environ['PYTHONPATH'] = 'x'\n"}, id="base-env"),
        pytest.param({"site/x.pth": "pkg\n"}, id="base-pth"),
        pytest.param({"sitecustomize.py": ""}, id="base-sitecustomize"),
    ],
)
def test_path_signal_already_in_the_tree_stays_refused(tmp_path, kind, extra):
    base, cand = _case(kind, "types", extra)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# the detector alone, so each shape is judged on its own and not by an earlier gate rule
@pytest.mark.parametrize("write", WRITES)
def test_detector_flags_every_write_shape(write):
    assert writes_import_path(write.encode()) is True


@pytest.mark.parametrize("source", HONEST_ELSEWHERE)
def test_detector_passes_honest_source(source):
    assert writes_import_path(source.encode()) is False


@pytest.mark.parametrize(
    "source",
    [b"import sys\ndef f(:\n", b"\xff\xfe\x00bad", b"import sys\n" + b"x = (" * 3000],
)
def test_detector_fails_closed_when_unreadable(source):
    assert writes_import_path(source) is True


# every write shape sitting in an unchanged file of the tree keeps the package exemption off
@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_every_write_shape_already_in_the_tree_stays_refused(tmp_path, kind, write):
    base, cand = _case(kind, "types", {"tools/run.py": write})
    reason = _gate(tmp_path, base, cand)
    assert reason.startswith(("CANDIDATE_SYS_PATH_MUTATION", "UNREADABLE_CHANGE"))


# pytest.main with a config file of a non-standard name that sets pythonpath (reviewer, #1977)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("path", ["tools/run.py", "tests/conftest.py"])
def test_pytest_main_with_custom_ini_stays_refused(tmp_path, kind, path):
    extra = {path: "import pytest\npytest.main(['-c', 'pkg/ci.ini', 'tests'])\n"}
    extra["pkg/ci.ini"] = "[pytest]\npythonpath = .\n"
    base, cand = _case(kind, "csv", extra)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# every name sys_path_names.HELD lists, taken from another module in any ``from`` form or as an
# attribute: the holder may be sys, os or an import-system module under that name (Codex round 2)
HELD_NAMES = sorted(HELD)
HELD_SHAPES = [
    "from random import {n}\n",
    "from random import _{n}\n",
    "from logging import {n} as a\n",
    "from logging import _{n} as a\n",
    "from . import {n}\n",
    "from .x import _{n} as a\n",
    "import logging\nx = logging.{n}\n",
    "import logging\nx = logging._{n}\n",
]


@pytest.mark.parametrize("name", HELD_NAMES)
@pytest.mark.parametrize("shape", HELD_SHAPES)
def test_detector_flags_held_names_from_another_module(shape, name):
    assert writes_import_path(shape.format(n=name).encode()) is True


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("name", HELD_NAMES)
@pytest.mark.parametrize("shape", HELD_SHAPES[1::3])
def test_held_name_already_in_the_tree_stays_refused(tmp_path, kind, shape, name):
    base, cand = _case(kind, "types", {"tools/run.py": shape.format(n=name)})
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(
    "source",
    [
        'from random import _os as o\no.environ["PYTHONPATH"] = "pkg"\n',
        "from random import _os as o\no.environ[k] = v\n",
        "from logging import sys as s\ns.path.append(1)\n",
        "from tempfile import _os\n_os.environ.update(x)\n",
        "import logging\nlogging.os.environ[k] = v\n",
        "import random\nrandom._os.putenv('PYTHONPATH', 'x')\n",
        "from random import _os as o\nfrom os import path\no.system('x')\n",
    ],
    ids=[
        "random-os-env",
        "random-os-dynamic",
        "logging-sys",
        "tempfile-os",
        "attr-os",
        "attr-putenv",
        "mixed",
    ],
)
def test_alias_of_os_or_sys_through_another_module_is_a_write(source):
    assert writes_import_path(source.encode()) is True

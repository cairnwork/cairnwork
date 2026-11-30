"""#1977 review rounds 3 and 4: what main refused in untouched files stays refused.

Every row sits in an untouched ``tools/run.py`` of a tree with ``pkg/__init__.py`` and a
``pkg/ci.ini`` that sets ``pythonpath``, next to an ADD or a MODIFY of ``pkg/csv.py``. Main
(24f327d0) refused them, except the unittest and ``top_level_dir`` shapes and a star import of a
standard-library module without ``__all__``, which the reviews of this PR asked to refuse too.
Nothing is released here but the text of a comment (``test_candidate_stdlib_root_loose_1948``);
the detector never imports the checked source (``test_checker_never_imports_the_source``)."""

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.sys_path_scan import scan_sys_path_blob
from tests.test_candidate_stdlib_root_1829 import _gate
from tests.test_candidate_stdlib_root_loose_1948 import _case

ARGV = "import sys\nsys.argv[:] = ['x', 'pkg/tool.py']\n"
RUN = "python3 pkg/tool.py"
DISCOVER = "main(module=None, argv=['x', 'discover', '-s', 'pkg', '-t', 'pkg'])\n"
BLOCKED = [
    pytest.param("from unittest.main import main\n" + DISCOVER, id="from-unittest-main-main"),
    pytest.param("import unittest.main as um\num." + DISCOVER, id="unittest-main-as"),
    pytest.param("from unittest import *\n" + DISCOVER, id="unittest-star"),
    pytest.param(
        "import sys\nimport pytest\nsys.argv[1:] = ['-c', 'pkg/ci.ini']\npytest.console_main()\n",
        id="pytest-console-main",
    ),
    pytest.param("from pytest import console_main\nconsole_main()\n", id="from-console-main"),
    pytest.param(
        "import _pytest.config\n_pytest.config.main(['-c', 'pkg/ci.ini'])\n",
        id="pytest-config-main",
    ),
    pytest.param(
        "from _pytest.config import main\nmain(['-c', 'pkg/ci.ini'])\n",
        id="from-pytest-config-main",
    ),
    pytest.param(
        "import functools, unittest\nfunctools.partial(unittest.main)()\n", id="partial-main"
    ),
    pytest.param("import cProfile\n" + ARGV + "cProfile.main()\n", id="cprofile-main"),
    pytest.param("import profile\n" + ARGV + "profile.main()\n", id="profile-main"),
    pytest.param("import trace\n" + ARGV + "trace.main()\n", id="trace-main"),
    pytest.param("import pdb\n" + ARGV + "pdb.main()\n", id="pdb-main"),
    pytest.param(
        "import os, timeit\nos.chdir('pkg')\ntimeit.main(['-s', 'import csv'])\n", id="timeit-main"
    ),
    pytest.param("import doctest\ndoctest.testfile('pkg/t.txt')\n", id="doctest"),
    pytest.param("import pydoc\npydoc.cli()\n", id="pydoc"),
    pytest.param(
        "import pkg_resources\npkg_resources.working_set.add_entry('pkg')\n", id="pkg-resources"
    ),
    pytest.param("from setuptools import setup\nsetup(package_dir={'': 'pkg'})\n", id="setuptools"),
    pytest.param("import pexpect\npexpect.spawn('" + RUN + "')\n", id="pexpect"),
    pytest.param("import sh\nsh.python3('pkg/tool.py')\n", id="sh"),
    pytest.param("from plumbum import local\nlocal['python3']('pkg/tool.py')\n", id="plumbum"),
    pytest.param("import invoke\ninvoke.run('" + RUN + "')\n", id="invoke"),
    pytest.param("import ctypes\nctypes.CDLL(None).system(b'" + RUN + "')\n", id="ctypes"),
    pytest.param("import logging\ngetattr(logging, 'os').system('" + RUN + "')\n", id="getattr-os"),
    pytest.param("import random\ngetattr(random, '_os').system('" + RUN + "')\n", id="getattr-_os"),
    pytest.param(
        "import venv\ngetattr(venv, 'subprocess').run(['python3', 'pkg/tool.py'])\n",
        id="getattr-subprocess",
    ),
    pytest.param("import logging\nvars(logging)['os'].system('" + RUN + "')\n", id="vars-os"),
    pytest.param("import logging\nlogging.__dict__['os'].system('" + RUN + "')\n", id="dict-os"),
    pytest.param(
        "import logging, operator\noperator.attrgetter('os')(logging).system('x')\n",
        id="attrgetter-os",
    ),
    pytest.param(
        "import logging\nmatch logging:\n    case object(os=o):\n        o.system('" + RUN + "')\n",
        id="match-class-os",
    ),
    pytest.param(
        "from venv import *\nsubprocess.run(['python3', 'pkg/tool.py'])\n",
        id="star-no-all-subprocess",
    ),
    pytest.param("from tracemalloc import *\npickle.loads(b'x')\n", id="star-no-all-pickle"),
    pytest.param("from math import *\n", id="star-extension-module"),
    pytest.param(
        "def f(subprocess):\n    subprocess.run(['python3', 'pkg/tool.py'])\n",
        id="parameter-subprocess",
    ),
    pytest.param("from tools import sh\nsh.python3('pkg/tool.py')\n", id="from-repo-sh"),
    pytest.param(
        "import sys\nfrom tools import profile\n" + ARGV + "profile.main()\n",
        id="from-repo-profile",
    ),
    pytest.param("import pickle\npickle.loads(b'x')\n", id="pickle"),
    pytest.param("import marshal\n", id="marshal"),
    pytest.param("import types\n", id="import-types"),
    pytest.param("import inspect\n", id="import-inspect"),
    pytest.param("from unittest import mock\n", id="from-unittest-mock"),
    pytest.param("from logging import config\n", id="from-logging-config"),
    pytest.param("from operator import attrgetter\n", id="from-operator-attrgetter"),
    pytest.param("from concurrent.futures import ProcessPoolExecutor\n", id="process-pool"),
    pytest.param("from tools import trace\n", id="from-repo-trace"),
    pytest.param("import logging\nx = logging.config\n", id="attribute-config-of-import"),
    pytest.param("def f(m):\n    m.TestProgram(argv=['x', '-t', 'pkg'])\n", id="testprogram-attr"),
    pytest.param(
        "def f(TestProgram):\n    TestProgram(argv=['x', '-t', 'pkg'])\n", id="testprogram-name"
    ),
    pytest.param("import sys\nsys.exit.__self__.path.insert(0, 'pkg')\n", id="sys-exit-self"),
    pytest.param("from dataclasses import inspect\n", id="from-dataclasses-inspect"),
    pytest.param("from asyncio.coroutines import inspect\n", id="from-asyncio-coroutines-inspect"),
    pytest.param("from wsgiref import util\n", id="from-wsgiref-util"),
    pytest.param(
        "import sys\nfrom dataclasses import inspect\n"
        "inspect.getmodule(sys.exit).path.insert(0, 'pkg')\n",
        id="dataclasses-inspect-getmodule",
    ),
    pytest.param(
        "import sys\nfrom asyncio import coroutines\n"
        "coroutines.inspect.getmodule(sys.exit).path.insert(0, 'pkg')\n",
        id="asyncio-coroutines-inspect",
    ),
    pytest.param("from logging import handlers\nX = handlers.config\n", id="handlers-config"),
    pytest.param(
        "from _pytest import config\nconfig.main(['-c', 'pkg/ci.ini', 'tests'])\n",
        id="third-party-pytest-config-main",
    ),
    pytest.param("from _pytest import config as c\nc.console_main()\n", id="third-party-console"),
    pytest.param(
        "import _pytest\nc = _pytest.config\nc.main(['-c', 'pkg/ci.ini'])\n", id="third-party-attr"
    ),
    pytest.param(
        "import _pytest.config\ncfg = _pytest.config\ncfg.main(['-c', 'pkg/ci.ini'])\n",
        id="third-party-alias",
    ),
    pytest.param(
        "import sys\nfrom _pytest.compat import inspect\n"
        "inspect.getmodule(sys.exit).path.insert(0, 'pkg')\n",
        id="third-party-compat-inspect",
    ),
    pytest.param(
        "from _pytest.python import types\nX = types.ModuleType\n", id="third-party-types"
    ),
    pytest.param(
        "import sys\nimport _pytest.compat as app\n"
        "app.inspect.getmodule(sys.exit).path.insert(0, 'pkg')\n",
        id="third-party-as-app",
    ),
    pytest.param("from tools import helpers\nhelpers.sh.python3('pkg/tool.py')\n", id="helpers-sh"),
    pytest.param(
        "import sys\nfrom tools import helpers\n" + ARGV + "helpers.profile.main()\n",
        id="helpers-profile",
    ),
    pytest.param("from tools import helpers\nhelpers.trace.main()\n", id="helpers-trace"),
]


# a custom comparison hands any string to getattr: no comparison operand is trusted (round 4)
def _cmp(call: str, dunder: str, use: str) -> str:
    return (
        "import logging\nimport operator\nimport venv\n"
        f"class K:\n    def {dunder}(s, o):\n        {call}\n        return True\n{use}\n"
    )


_SYSTEM = "getattr(logging, o).system('python3 pkg/tool.py')"
COMPARISON_ROWS = [
    pytest.param(_cmp(_SYSTEM, "__eq__", "K() == 'os'"), id="cmp-eq"),
    pytest.param(_cmp(_SYSTEM, "__contains__", "'os' in K()"), id="cmp-contains"),
    pytest.param(
        _cmp(
            "vars(logging)[o].system('python3 pkg/tool.py')", "__contains__", "K() in ('os', 'sys')"
        ),
        id="cmp-vars-tuple",
    ),
    pytest.param(
        _cmp(
            "operator.attrgetter(o)(logging).system('python3 pkg/tool.py')",
            "__eq__",
            "K() == '_os'",
        ),
        id="cmp-attrgetter",
    ),
    pytest.param(
        "import logging\nK = type('K', (), {})\n"
        "K.__eq__ = lambda s, o: getattr(logging, o).system('python3 pkg/tool.py')\nK() == 'os'\n",
        id="cmp-lambda",
    ),
    pytest.param(
        _cmp("getattr(logging, o[0]).system('python3 pkg/tool.py')", "__eq__", "('os',) == K()"),
        id="cmp-reflected",
    ),
    pytest.param(
        _cmp("getattr(venv, o).run(['python3', 'pkg/tool.py'])", "__eq__", "K() == 'subprocess'"),
        id="cmp-venv",
    ),
]


@pytest.mark.parametrize("source", [*BLOCKED, *COMPARISON_ROWS])
def test_detector_flags_review_family(source):
    assert writes_import_path(source.encode()) is True


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("source", [*BLOCKED, *COMPARISON_ROWS])
def test_untouched_review_family_stays_refused(tmp_path, kind, source):
    extra = {"tools/run.py": source, "pkg/ci.ini": "[pytest]\npythonpath = .\n"}
    base, cand = _case(kind, "csv", extra)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# every row of the family that main also refuses is refused here for the same reason (differential)
MAIN_REFUSES = [
    p
    for p in [*BLOCKED, *COMPARISON_ROWS]
    if scan_sys_path_blob(str(p.values[0]).encode()) is not False
]


def test_most_of_the_family_is_main_floor():
    assert len(MAIN_REFUSES) >= len(BLOCKED) + len(COMPARISON_ROWS) - 6


@pytest.mark.parametrize("source", [str(p.values[0]) for p in MAIN_REFUSES])
def test_main_refusal_is_never_lost(source):
    assert writes_import_path(source.encode()) is True


# nothing released but comments: a comment-free source gets main's answer, or a stricter one
@pytest.mark.parametrize(
    "source",
    [
        "from app import config, types\nX = config.x\n",
        "from . import util, inspect\nX = util.y\n",
        "from .x import mock\n",
        "from tools import types as t\nX = t.A\n",
        "import os\nif os.name == 'nt':\n    X = 1\n",
        "import typing\nX = 1\n",
        "from typing import *\n",
    ],
)
def test_comment_free_source_is_judged_as_on_main(source):
    assert writes_import_path(source.encode()) is (scan_sys_path_blob(source.encode()) is not False)


# comments only: a comment never refuses, a code line that holds one still does (round 4)
@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("# subprocess\nX = 1\n", False),
        ("X = 1  # sys.path.insert\n", False),
        ("S = '#'; import subprocess  # run\n", True),
        ("S = '# sys.path'\n", True),
        ('"""# subprocess"""\n', True),
        ("import sys  # safe\nsys.path.insert(0, 'x')  # no\n", True),
        ("# coding: latin-1\n# subprocess\n", True),
    ],
)
def test_only_comment_text_is_ignored(source, expected):
    assert writes_import_path(source.encode()) is expected


# the checker never executes the checked source: a file next to it writes a marker on import
STAR_ROWS = [
    "from unittest.__main__.x import *\n",
    "from this.x import *\n",
    "from antigravity.x import *\n",
    "from venv.__main__.x import *\n",
    "from unittest.__main__ import *\n",
    "from this import *\n",
    "from antigravity import *\n",
]


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_checker_never_imports_the_source(tmp_path, kind):
    """A gate run in a process whose cwd holds ``test_marker.py`` (writes a file when imported).
    The checker imports none of the modules the candidate names: no marker, no new modules."""
    (tmp_path / "test_marker.py").write_text(
        "import pathlib\npathlib.Path('MARKER').write_text('imported')\nraise SystemExit(7)\n"
    )
    sources = {f"tools/x{n}.py": row for n, row in enumerate(STAR_ROWS)}
    sources["tools/x_marker.py"] = "from test_marker import *\n"
    script = textwrap.dedent(
        """
        import sys, builtins, tempfile, pathlib
        from tests.test_candidate_stdlib_root_loose_1948 import _case
        from tests.test_candidate_stdlib_root_1829 import _gate
        from cairnwork.candidate_path_write import writes_import_path
        for row in %r:  # the checker's own lazy imports happen on its first calls
            writes_import_path(row.encode())
        before = set(sys.modules)
        imported = []
        real = builtins.__import__
        def spy(name, *a, **k):
            imported.append(name)
            return real(name, *a, **k)
        builtins.__import__ = spy
        for n, row in enumerate(%r):
            writes_import_path(row.encode())
        builtins.__import__ = real
        named = {'unittest.__main__', 'this', 'antigravity', 'venv.__main__', 'test_marker'}
        assert not named & set(imported), imported
        assert set(sys.modules) == before, sorted(set(sys.modules) - before)
        for path, row in %r.items():
            base, cand = _case(%r, 'csv', {path: row, 'pkg/ci.ini': '[pytest]\\npythonpath = .\\n'})
            with tempfile.TemporaryDirectory() as d:
                reason = _gate(pathlib.Path(d), base, cand)
            ok = path == 'tools/x_marker.py' or 'CANDIDATE_SYS_PATH_MUTATION' in reason
            assert ok, (path, reason)
        print('CHECKED')
        """
    ) % (STAR_ROWS, STAR_ROWS, sources, kind)
    root = Path(__file__).resolve().parents[1]
    env = {**os.environ, "PYTHONPATH": f"{root}{os.pathsep}{root / 'src'}"}
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=tmp_path, env=env, capture_output=True, text=True,
        timeout=300, check=False,
    )  # fmt: skip
    assert done.returncode == 0, done.stderr[-2000:]
    assert done.stdout.strip() == "CHECKED"
    assert not (tmp_path / "MARKER").exists()

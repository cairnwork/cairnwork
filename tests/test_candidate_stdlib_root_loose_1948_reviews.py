"""#1977 review rounds 3: what main refused in untouched target-repo files stays refused.

Every row sits in an untouched ``tools/run.py`` of a tree with ``pkg/__init__.py`` and a
``pkg/ci.ini`` that sets ``pythonpath``, next to an ADD or a MODIFY of ``pkg/csv.py``. Main
(24f327d0) refused all of them; only a name a target-repo module hands out under a
``HELD_IF_IMPORTED`` name (``config``, ``types``, ``mock``, ``util``, ``inspect``) was meant to
become honest."""

import pytest

from cairnwork.candidate_path_write import writes_import_path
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
]


@pytest.mark.parametrize("source", BLOCKED)
def test_detector_flags_review_family(source):
    assert writes_import_path(source.encode()) is True


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("source", BLOCKED)
def test_untouched_review_family_stays_refused(tmp_path, kind, source):
    extra = {"tools/run.py": source, "pkg/ci.ini": "[pytest]\npythonpath = .\n"}
    base, cand = _case(kind, "csv", extra)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# a name a target-repo module hands out is the one approved narrowing
HONEST = [
    "from app import config, types\nX = config.x\n",
    "from . import util, inspect\nX = util.y\n",
    "from .x import mock\n",
    "from tools import types as t\nX = t.A\n",
    "from math import pi\nfrom typing import *\n",
    "def f(o):\n    return o.os_name, o.config\n",
    "import os\nif os.name == 'nt':\n    X = 1\nelif os.name in ('posix', 'java'):\n    X = 2\n",
]


@pytest.mark.parametrize("source", HONEST)
def test_target_repo_names_stay_honest(source):
    assert writes_import_path(source.encode()) is False

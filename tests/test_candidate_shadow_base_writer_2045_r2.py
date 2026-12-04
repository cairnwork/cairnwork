# ruff: noqa: E501
"""#2045 round 2: exemptions gone, every test-reachable name form counted, every path-write form seen."""

import pytest
from test_candidate_stdlib_root_1829 import BODY, _gate

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
DEPS = '[project]\nname = "p"\ndependencies = ["requests"]\n'
TREQ = "import requests\n\n\ndef test_x():\n    assert requests\n"
QUIET = "def test_x():\n    assert True\n"
WRITER = "import sys\n\nsys.path.insert(0, 'vendor')\n"
BASE = {
    "pyproject.toml": DEPS,
    "tests/test_a.py": TREQ,
    "app/__init__.py": "",
    "app/boot.py": WRITER,
    "vendor/keep.py": BODY,
}
QBASE = {**BASE, "tests/test_a.py": QUIET}
REQ = {"vendor/requests.py": BODY}
PLUG = {"vendor/plugmod.py": BODY}
NOSIG = {"pyproject.toml": DEPS, "tests/test_a.py": TREQ, "vendor/keep.py": BODY}
TOX = "[testenv]\nsetenv =\n    PYTHONPATH = {toxinidir}/vendor\n"
DOCPY = 'def f():\n    """\n    >>> import importlib\n    >>> importlib.import_module("requests")\n    """\n'


def _docs(text, name="tests/test_notes.txt"):
    return {**BASE, "tests/test_a.py": QUIET, name: text}


def _rooted(root):
    return {**BASE, "app/boot.py": WRITER.replace("vendor", root), f"{root}/keep.py": BODY}


BLOCKED = [
    pytest.param(
        {**BASE, "vendor/__init__.py": ""}, REQ, id="1-regular-package-under-written-root"
    ),
    pytest.param(_rooted("src"), {"src/requests.py": BODY}, id="1-src-root-module"),
    pytest.param(_rooted("lib"), {"lib/requests.py": BODY}, id="1-lib-root-module"),
    pytest.param(
        {**QBASE, "pytest.ini": "[pytest]\naddopts = -p plugmod\n"}, PLUG, id="2-addopts-p-plugin"
    ),
    pytest.param(
        {**QBASE, "pytest.ini": "[pytest]\naddopts = -q -pplugmod\n"},
        PLUG,
        id="2-addopts-attached-p",
    ),
    pytest.param(
        {
            **QBASE,
            "pyproject.toml": '[project]\nname="p"\n[project.entry-points.pytest11]\nx = "plugmod"\n',
        },
        PLUG,
        id="2-pytest11-pyproject",
    ),
    pytest.param(
        {**QBASE, "setup.cfg": "[options.entry_points]\npytest11 =\n    x = plugmod.sub:hook\n"},
        PLUG,
        id="2-pytest11-setup-cfg",
    ),
    pytest.param(
        {
            **QBASE,
            "setup.py": "from setuptools import setup\nsetup(entry_points={'pytest11': ['x = plugmod']})\n",
        },
        PLUG,
        id="2-pytest11-setup-py",
    ),
    pytest.param(
        _docs(">>> if True:\n...     import requests\n"), REQ, id="3-text-doctest-continuation"
    ),
    pytest.param(
        _docs('>>> import importlib\n>>> importlib.import_module("requests")\n'),
        REQ,
        id="3-text-doctest-import-module",
    ),
    pytest.param(_docs(">>> __import__('requests')\n"), REQ, id="3-text-doctest-dunder-import"),
    pytest.param({**QBASE, "app/api.py": DOCPY}, REQ, id="3-py-docstring-import-module"),
    pytest.param(
        {
            **QBASE,
            "tests/conftest.py": "def plugins():\n    return ['x']\n\n\npytest_plugins = plugins()\n",
        },
        {"vendor/anything.py": BODY},
        id="4-dynamic-pytest-plugins",
    ),
    pytest.param(
        {
            **QBASE,
            "tests/test_a.py": "import importlib\n\n\ndef test_x(name):\n    importlib.import_module(name)\n",
        },
        {"vendor/anything.py": BODY},
        id="4-dynamic-import-module-in-test",
    ),
    pytest.param({**NOSIG, "tox.ini": TOX}, REQ, id="5-tox-setenv-pythonpath"),
    pytest.param(
        {
            **NOSIG,
            "setup.cfg": "[tox:tox]\nenvlist = py\n[testenv]\nsetenv = PYTHONPATH={toxinidir}/vendor\n",
        },
        REQ,
        id="5-setup-cfg-tox",
    ),
    pytest.param(
        {
            **NOSIG,
            "pyproject.toml": DEPS
            + '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\nsetenv = PYTHONPATH={toxinidir}/vendor\n"""\n',
        },
        REQ,
        id="5-pyproject-tool-tox",
    ),
    pytest.param(
        {
            **NOSIG,
            "noxfile.py": "import nox\n\n\n@nox.session\ndef t(session):\n    session.env['PYTHONPATH'] = 'vendor'\n    session.run('pytest')\n",
        },
        REQ,
        id="5-noxfile-env",
    ),
    pytest.param(
        {**NOSIG, "tests/conftest.py": ""},
        {"tests/requests.py": BODY},
        id="5-implicit-conftest-dir",
    ),
    pytest.param(
        {**NOSIG, "tests/conftest.py": ""}, {"requests.py": BODY}, id="5-implicit-rootdir"
    ),
    pytest.param(
        {**BASE, "app/boot.py": "import sys\n\n\ndef add(p):\n    sys.path.insert(0, p)\n"},
        {"elsewhere/requests.py": BODY},
        id="5-non-literal-writer-argument-any-root",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": "import internal\n\n\ndef test_x():\n    assert internal\n",
            "other/internal.py": BODY,
        },
        {"vendor/internal.py": BODY},
        id="7-name-exists-elsewhere-in-base",
    ),
    pytest.param(
        {
            **BASE,
            "tests/test_a.py": "import itertools_x\n\n\ndef test_x():\n    assert 1\n",
            "pyproject.toml": '[project]\nname="p"\ndependencies=["itertools-x"]\n',
        },
        {"vendor/itertools_x.py": BODY},
        id="7-missing-but-declared-dependency",
    ),
]

PASSED = [
    pytest.param(BASE, {"vendor/newthing.py": BODY}, id="1-new-name-under-written-root"),
    pytest.param(
        {**BASE, "vendor/__init__.py": ""},
        {"vendor/newthing.py": BODY},
        id="1-new-name-in-regular-package",
    ),
    pytest.param(_rooted("src"), {"src/newhelper.py": BODY}, id="1-new-name-in-src"),
    pytest.param(
        {**QBASE, "pytest.ini": "[pytest]\naddopts = -p plugmod\n"},
        {"vendor/other.py": BODY},
        id="2-unrelated-module-with-p-plugin",
    ),
    pytest.param(
        {
            **QBASE,
            "pyproject.toml": '[project]\nname="p"\n[project.entry-points.pytest11]\nx = "plugmod"\n',
        },
        {"vendor/other.py": BODY},
        id="2-unrelated-module-with-entry-point",
    ),
    pytest.param(
        _docs(">>> import mathx\n>>> if 1:\n...     import other_x\n"),
        REQ,
        id="3-doctest-imports-other-names",
    ),
    pytest.param(
        {**QBASE, "app/api.py": DOCPY.replace("requests", "otherthing")},
        REQ,
        id="3-py-docstring-other-name",
    ),
    pytest.param(
        {**QBASE, "tests/conftest.py": "pytest_plugins = ['helperplug']\n"},
        REQ,
        id="4-literal-plugin-unrelated",
    ),
    pytest.param(
        {**QBASE, "tests/conftest.py": "pytest_plugins = ('helperplug', 'tests.other')\n"},
        {"vendor/third.py": BODY},
        id="4-literal-tuple-unrelated",
    ),
    pytest.param(
        {**NOSIG, "tox.ini": "[testenv]\nsetenv =\n    FOO = 1\ncommands = pytest\n"},
        REQ,
        id="5-unrelated-tox-settings",
    ),
    pytest.param(
        {
            **NOSIG,
            "noxfile.py": "import nox\n\n\n@nox.session\ndef t(session):\n    session.run('pytest')\n",
        },
        REQ,
        id="5-unrelated-noxfile",
    ),
    pytest.param(
        {**NOSIG, "tests/conftest.py": ""},
        {"tests/helpers.py": BODY},
        id="5-implicit-new-helper-name",
    ),
    pytest.param(
        {**NOSIG, "tests/conftest.py": "", "tests/requests_x.py": BODY},
        {"tests/requests_x.py": BODY + "Y = 2\n"},
        id="5-implicit-edit-existing",
    ),
    pytest.param(
        {**BASE, "app/client.py": "import helperx\n"},
        {"vendor/helperx.py": BODY},
        id="6-name-only-app-code-imports",
    ),
    pytest.param(
        {**BASE, "tests/test_a.py": "import newlib\n\n\ndef test_x():\n    assert newlib\n"},
        {"vendor/newlib.py": BODY},
        id="7-fill-missing-import",
    ),
    pytest.param(
        {**BASE, "tests/test_a.py": "import newlib\n\n\ndef test_x():\n    assert newlib\n"},
        {"src/newlib.py": BODY},
        id="7-fill-missing-import-src",
    ),
]


@pytest.mark.parametrize(("base", "cand"), BLOCKED)
def test_round2_refused(tmp_path, base, cand):
    assert BLOCK in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(("base", "cand"), PASSED)
def test_round2_accepted(tmp_path, base, cand):
    assert _gate(tmp_path, base, cand) == ""

"""#2048 round 5: pytest_addoption options whose parsing of addopts may turn doctest on."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_families_2048_r3 import ADD, BLOCK, PKG, _gate  # noqa: E402
from test_candidate_stdlib_root_1829 import BODY  # noqa: E402

INI = "[pytest]\naddopts = --dt\n"
ACTION = (
    "import argparse\n\n\n"
    "class On(argparse.Action):\n"
    "    def __call__(self, parser, namespace, values, option_string=None):\n"
    "        setattr(namespace, 'doctest' + 'modules', True)\n\n\n"
    "def pytest_addoption(parser):\n"
    "    parser.addoption('--dt', action=On, nargs=0)\n"
)
HELPER_ACTION = "class On:\n    pass\n"
BLOCKS = [
    ({"pytest.ini": INI, "conftest.py": ACTION}, "custom-action-via-addopts"),
    (
        {
            "pytest.ini": INI,
            "conftest.py": "import helper\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--dt', action=helper.On, nargs=0)\n",
            "helper.py": HELPER_ACTION,
        },
        "action-from-helper-no-argparse",
    ),
    (
        {
            "pytest.ini": INI,
            "conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--dt', action='store_true', dest='doctest' + 'modules')\n",
        },
        "computed-dest",
    ),
    (
        {
            "pytest.ini": INI,
            "conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--dt', action='store_true', dest='doctestmodules')\n",
        },
        "literal-doctest-dest",
    ),
    (
        {
            "pytest.ini": INI,
            "conftest.py": "import helper\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--dt', **helper.KW)\n",
            "helper.py": "KW = {}\n",
        },
        "splatted-keywords",
    ),
    (
        {
            "conftest.py": "from argparse import _StoreTrueAction as A\n\nA.__call__ = print\n",
        },
        "argparse-patched",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    s = setattr\n    s(config, 'x', 1)\n",
        },
        "setattr-alias",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    n = 'x'\n    setattr(config, n, 1)\n",
        },
        "setattr-computed-name",
    ),
    (
        {
            "pytest.ini": "[pytest]\n",
            "conftest.py": "def pytest_addoption(parser):\n    parser.addini('doctest_encoding', 'x', default='utf-7')\n",
            "tests/test_doc.txt": b"+AD4-+AD4-+AD4- 1\n",
        },
        "addini-encoding-default",
    ),
    (
        # round 6: was a must-pass. The hook parameter goes to setattr (a function), which the
        # allowlist refuses, and the path scanner refuses every setattr in any case.
        {"conftest.py": "def pytest_report_header(config):\n    setattr(config, 'x', 1)\n"},
        "literal-setattr",
    ),
]


@pytest.mark.parametrize(("extra", "_id"), BLOCKS, ids=[b[1] for b in BLOCKS])
def test_blocks(tmp_path, extra, _id):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, ADD)


@pytest.mark.parametrize(("extra", "_id"), BLOCKS, ids=[b[1] for b in BLOCKS])
def test_passes_without_stdlib_member(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, {"pkg/fine.py": BODY}) == ""


PASSES = [
    (
        {
            "pytest.ini": "[pytest]\naddopts = -q\n",
            # round 6: no getattr here, the path scanner refuses every getattr and would
            # make this case red for that reason (it is the gate's "loose" mode)
            "conftest.py": "import pytest\n\n\n@pytest.fixture\ndef thing(request):\n    return request.param\n",
        },
        "fixtures-only-conftest",
    ),
    (
        {
            "pytest.ini": "[pytest]\naddopts = --runslow\n",
            "conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--runslow', action='store_true', default=False, dest='runslow', help='run slow tests')\n",
        },
        "unrelated-addoption-via-addopts",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser):\n    group = parser.getgroup('x')\n    group.addoption('--env', action='append', default=[])\n"
        },
        "group-append-option",
    ),
]


@pytest.mark.parametrize(("extra", "_id"), PASSES, ids=[p[1] for p in PASSES])
def test_must_pass(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, ADD) == ""

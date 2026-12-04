"""#2048 round 4: doctest_encoding codecs and plugin registration routes."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_families_2048_r3 import ADD, BLOCK, PKG, _gate  # noqa: E402
from test_candidate_stdlib_root_1829 import BODY  # noqa: E402

U7 = b"+AD4-+AD4-+AD4- 1\n"
ESC = b"\\x3e\\x3e\\x3e 1\n"
PLAIN = "plain notes\n"
HELPER = "X = 1\n"


def _ini(enc: str) -> str:
    return f"[pytest]\ndoctest_encoding = {enc}\n"


def _toml(enc: str) -> str:
    return f'[tool.pytest.ini_options]\ndoctest_encoding = "{enc}"\n'


ENC_BLOCKS = [
    ({"pytest.ini": _ini("utf-7"), "tests/test_doc.txt": U7}, "x1-utf7-ini"),
    ({"pytest.ini": _ini("unicode_escape"), "tests/test_doc.txt": ESC}, "x2-unicode-escape"),
    ({"pyproject.toml": _toml("utf-7"), "tests/test_doc.txt": U7}, "x2b-utf7-pyproject"),
    ({"pytest.ini": _ini("raw_unicode_escape"), "tests/test_doc.txt": ESC}, "raw-unicode-escape"),
    ({"pytest.ini": _ini("utf-16"), "tests/test_data.txt": PLAIN}, "utf-16"),
    ({"tox.ini": "[pytest]\ndoctest_encoding = utf-7\n", "tests/test_data.txt": PLAIN}, "tox-ini"),
    (
        {"setup.cfg": "[tool:pytest]\ndoctest_encoding = utf-7\n", "test_data.txt": PLAIN},
        "setup-cfg",
    ),
    (
        {"pyproject.toml": '[tool.pytest]\ndoctest_encoding = "utf-7"\n', "docs/test_a.txt": PLAIN},
        "tool-pytest",
    ),
    (
        {"pytest.toml": '[pytest]\ndoctest_encoding = "utf-7"\n', "test_data.txt": PLAIN},
        "pytest-toml",
    ),
    ({".pytest.ini": _ini("utf-7"), "test_data.txt": PLAIN}, "dot-pytest-ini"),
    ({"pytest.ini": _ini("no-such-codec"), "test_data.txt": PLAIN}, "unknown-codec"),
]
PY_BLOCKS = [
    (
        {
            "conftest.py": "import helper\n\n\ndef pytest_addoption(parser, pluginmanager):\n    pluginmanager.register(helper)\n",
            "helper.py": HELPER,
        },
        "x7-register-in-addoption",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin(modname='helper')\n",
            "helper.py": HELPER,
        },
        "x8-import-plugin-keyword",
    ),
    (
        {
            "conftest.py": "import helper\n\n\ndef pytest_configure(config):\n    config.pluginmanager.register(helper)\n",
            "helper.py": HELPER,
        },
        "configure-register",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    name = 'helper'\n    pluginmanager.import_plugin(name)\n",
            "helper.py": HELPER,
        },
        "import-plugin-variable",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin(f'hel{1}')\n"
        },
        "import-plugin-fstring",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('helper', consider_entry_points=True)\n",
            "helper.py": HELPER,
        },
        "import-plugin-extra-keyword",
    ),
    (
        {
            "conftest.py": "pytest_plugins = ['mid']\n",
            "mid.py": "def f(pm, h):\n    pm.register(h)\n",
        },
        "followed-plugin-register",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    getattr(pluginmanager, 'register')(1)\n"
        },
        "getattr-register-string",
    ),
]


@pytest.mark.parametrize(
    ("extra", "_id"), ENC_BLOCKS + PY_BLOCKS, ids=[b[1] for b in ENC_BLOCKS + PY_BLOCKS]
)
def test_blocks(tmp_path, extra, _id):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, ADD)


@pytest.mark.parametrize(
    ("extra", "_id"), ENC_BLOCKS + PY_BLOCKS, ids=[b[1] for b in ENC_BLOCKS + PY_BLOCKS]
)
def test_passes_without_stdlib_member(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, {"pkg/fine.py": BODY}) == ""


PASSES = [
    ({"tests/test_data.txt": PLAIN}, "no-encoding-set"),
    ({"pytest.ini": _ini("utf-8"), "tests/test_data.txt": PLAIN}, "utf-8"),
    ({"pytest.ini": _ini("UTF8"), "tests/test_data.txt": PLAIN}, "UTF8"),
    ({"pytest.ini": _ini("ascii"), "tests/test_data.txt": PLAIN}, "ascii"),
    ({"pytest.ini": _ini("latin-1".replace("latin-1", "utf_8")), "test_data.txt": PLAIN}, "utf_8"),
    ({"pytest.ini": _ini("utf-7")}, "odd-encoding-no-text-file"),
    ({"pytest.ini": _ini("utf-7"), "tests/notes.txt": PLAIN}, "odd-encoding-non-glob-txt"),
    (
        {"conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--x', default=1)\n"},
        "addoption-only",
    ),
    (
        {
            "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('helper')\n",
            "helper.py": HELPER,
        },
        "literal-import-plugin",
    ),
    (
        {"conftest.py": "import pytest\n\n\n@pytest.fixture\ndef f():\n    return 1\n"},
        "fixtures-only",
    ),
]


@pytest.mark.parametrize(("extra", "_id"), PASSES, ids=[p[1] for p in PASSES])
def test_must_pass(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, ADD) == ""

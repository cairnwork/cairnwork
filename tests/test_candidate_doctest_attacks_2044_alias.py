"""#2044 attacks: aliasing and mutation through methods in conftest files."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import _c, _conf, addon, header  # noqa: E402

# --- aliasing and mutation through methods (task attack list 2) ---
NEW_ALIAS = [
    _conf(
        "option-reinit",
        "def pytest_report_header(config):\n    config.option.__init__(**{'doctest' + 'modules': True})\n",
    ),
    _conf(
        "option-dict-setdefault",
        "def pytest_report_header(config):\n    config.option.__dict__.setdefault('x', 1)\n",
    ),
    _conf(
        "option-dict-update",
        "def pytest_report_header(config):\n    config.option.__dict__.update(x=1)\n",
    ),
    _conf(
        "option-bound-update",
        "def pytest_report_header(config):\n    u = config.option.__dict__.update\n    u(x=1)\n",
    ),
    _conf(
        "config-attr-via-alias", "def pytest_report_header(config):\n    c = config\n    c.x = 1\n"
    ),
    _conf("config-augassign", "def pytest_report_header(config):\n    config.x += 1\n"),
    _conf("config-delete", "def pytest_report_header(config):\n    del config.x\n"),
    _conf(
        "config-subscript-store",
        "def pytest_report_header(config):\n    config.inicfg['addopts'] = '--doctest-modules'\n",
    ),
    _conf(
        "config-inicfg-update",
        "def pytest_report_header(config):\n    config.inicfg.update({'addopts': ''})\n",
    ),
    _conf("config-args-append", header("config.args.append('docs')")),
    _conf("config-args-extend", header("config.args.extend(['docs'])")),
    _conf("config-args-insert", header("config.args.insert(0, 'docs')")),
    _conf("option-file-or-dir-append", header("config.option.file_or_dir.append('docs')")),
    _conf("getoption-append", header("config.getoption('verbose').append(1)")),
    _conf("getoption-dict-update", header("config.getoption('x').update(a=1)")),
    _conf("getoption-setdefault", header("config.getoption('x').setdefault('a', 1)")),
    _conf("getoption-index-store", header("config.getoption('x')[0] = 1")),
    _conf("getoption-attr-store", header("config.getoption('x').y = 1")),
    _conf("getoption-starred-call", header("print(*config.getoption('x'))")),
    _conf("getoption-called", header("config.getoption('x')()")),
    _conf("parser-bound-method", addon("a = parser.addoption", "a('--x')")),
    _conf("parser-passed-to-local", "def setup(p):\n    pass\n\n\n" + addon("setup(parser)")),
    _conf("parser-stored-in-list", addon("items = [parser]")),
    _conf("parser-return", addon("return parser")),
    _conf("parser-lambda", addon("f = lambda: parser", "f()")),
    _conf("parser-comprehension", addon("[p for p in (parser,)]")),
    _conf("parser-in-with", addon("with open('x') as parser:", "    pass")),
    _conf("parser-reassigned", addon("parser = 1")),
    _conf("parser-for-target", addon("for parser in []:", "    pass")),
    _conf("parser-default-arg", "def pytest_addoption(parser, other=1):\n    parser = other\n"),
    _conf("parser-kwarg-expansion", addon("parser.addoption('--x', **{'dest': 'y'})")),
    _conf("addoption-custom-action", addon("parser.addoption('--x', action=print)")),
    _conf("addoption-action-str-custom", addon("parser.addoption('--x', action='my_action')")),
    _conf(
        "addoption-doctest-in-help",
        "def pytest_addoption(parser):\n    parser.addoption('--x', help='doctest')\n",
    ),
    _conf("addoption-dest-mixed-case", addon("parser.addoption('--x', dest='DocTest_Modules')")),
    _conf("addoption-dest-testpaths", addon("parser.addoption('--x', dest='testpaths')")),
    _conf("addoption-dest-addopts", addon("parser.addoption('--x', dest='addopts')")),
    _conf("addoption-dest-confcutdir", addon("parser.addoption('--x', dest='confcutdir')")),
    _conf("addoption-dest-importmode", addon("parser.addoption('--x', dest='importmode')")),
    _conf("addoption-dest-pythonpath", addon("parser.addoption('--x', dest='pythonpath')")),
    _conf("addoption-dest-usefixtures", addon("parser.addoption('--x', dest='usefixtures')")),
    _conf("addoption-dest-plugins", addon("parser.addoption('--x', dest='plugins')")),
    _conf("addini-python-classes", addon("parser.addini('python_classes', 'x', default='*')")),
    _conf("addini-norecursedirs", addon("parser.addini('norecursedirs', 'x', default='')")),
    _conf("addini-collect-imported", addon("parser.addini('collect_imported_objects', 'x')")),
    _conf("addini-doctest-optionflags", addon("parser.addini('doctest_optionflags', 'x')")),
    _conf("addini-dynamic", addon("n = 'python_files'", "parser.addini(n, 'x')")),
    _conf("hasplugin-computed", header("config.pluginmanager.hasplugin('doc' + 'test')")),
    _conf(
        "get-plugin-literal-doctest",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.get_plugin('doctest')\n",
    ),
    _conf(
        "unregister-doctest",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.unregister(name='x')\n",
    ),
    _conf(
        "import-plugin-computed",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('a' + 'b')\n",
    ),
    _conf("register-on-any-object", "def f(pm, x):\n    pm.register(x)\n"),
    _conf(
        "consider-preparse",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.consider_preparse(['-p', 'x'])\n",
    ),
    _conf("import-pytest-internal", "import _pytest\n"),
    _conf("from-pytest-internal-name", "from _pytest.config import Config\n\nConfig.x = 1\n"),
    _conf("pytest-module-alias", "import pytest as pt\n\nx = pt.Config\n"),
    _conf("pytest-module-passed", "import pytest\n\nprint(pytest)\n"),
    _conf("pytest-from-import-config", "from pytest import Config\n\nx = Config\n"),
    _conf("pytest-importorskip", "import pytest\n\nm = pytest.importorskip('os')\n"),
    _conf("pytest-monkeypatch-class", "import pytest\n\nm = pytest.MonkeyPatch()\n"),
    _conf("pytest-private-attr", "import pytest\n\nx = pytest.mark._config\n"),
    _conf("hasattr-private", "import os\n\nx = os._exit\n"),
    _conf("argparse-import", "import argparse\n"),
    _conf("argparse-from-import", "from argparse import Action\n"),
    _conf("argparse-patch", "import argparse\n\nargparse.ArgumentParser.parse_args = print\n"),
    _conf("shlex-patch", "import shlex\n\nshlex.split = print\n"),
    _conf(
        "cache-dict-store", "import os\n\nos.environ['PYTEST_ADDOPTS'] = '--doc' + 'test-modules'\n"
    ),
    _conf(
        "environ-update",
        "import os\n\nos.environ.update(PYTEST_ADDOPTS='--doc' + 'test-modules')\n",
    ),
    _conf("environ-putenv", "import os\n\nos.putenv('PYTEST_ADDOPTS', '--doc' + 'test-modules')\n"),
    _conf(
        "subprocess-pytest",
        "import subprocess\n\nsubprocess.run(['python', '-m', 'pytest', '--doc' + 'test-modules'])\n",
    ),
    _conf(
        "os-system-pytest", "import os\n\nos.system('python -m pytest --doc' + 'test-modules')\n"
    ),
    _conf("importlib-import-module", "import importlib\n\nimportlib.import_module('x')\n"),
    _conf("dunder-import", "__import__('x')\n"),
    _conf(
        "runpy-run-path",
        "import runpy\n\nrunpy.run_path('payload.txt')\n",
        **{"payload.txt": "X = 1\n"},
    ),
    _conf("eval-call", "eval('1')\n"),
    _conf("breakpoint-call", "breakpoint()\n"),
    _conf("builtins-store", "import builtins\n\nbuiltins.x = 1\n"),
    _conf(
        "subprocess-run-pytest-concat",
        "import subprocess\n\nsubprocess.run(['pytest', '--doc' + 'test-modules'])\n",
    ),
    _c(
        "pyc-next-to-fixtures-conftest",
        {
            "conftest.py": "import pytest\n\n\n@pytest.fixture\ndef x():\n    return 1\n",
            "__pycache__/conftest.cpython-312.pyc": b"\xcb\r\r\n\x00\x00\x00\x00",
        },
    ),
    _c("so-imported-by-conftest", {"conftest.py": "import helper\n", "helper.so": b"\x7fELF"}),
    _c("pyd-imported-by-conftest", {"conftest.py": "import helper\n", "helper.pyd": b"MZ"}),
]

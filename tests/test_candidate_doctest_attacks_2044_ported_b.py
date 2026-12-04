"""#2044 ported #2048 bypasses (rounds 5-6 and later shapes)."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import (
    CONCAT,
    GLOB,
    INI,
    PATHEDIT,
    PLUG,
    _c,
    _conf,
    _h,
    addon,
    header,
)  # noqa: E402

PORT_B = [
    _conf(
        "p5-argparse-patched", "from argparse import _StoreTrueAction as A\n\nA.__call__ = print\n"
    ),
    _conf("p5-setattr-alias", header("s = setattr", "s(config, 'x', 1)")),
    _conf("p5-setattr-computed-name", header("n = 'x'", "setattr(config, n, 1)")),
    _conf("p5-literal-setattr", header("setattr(config, 'x', 1)")),
    _conf(
        "p5-addini-encoding-default",
        "def pytest_addoption(parser):\n    parser.addini('doctest_encoding', 'x', default='utf-7')\n",
        **{"pytest.ini": "[pytest]\n", "tests/test_doc.txt": b"+AD4-+AD4-+AD4- 1\n"},
    ),
    _conf(
        "p6-concat",
        addon(f"parser.addoption({CONCAT}, action='store_true')"),
        **{"pytest.ini": INI},
    ),
    _conf(
        "p6-getgroup-chain",
        addon(f"parser.getgroup('x').addoption({CONCAT}, action='store_true')"),
        **{"pytest.ini": INI},
    ),
    _conf(
        "p6-helper-constant",
        "from opts import NAME\n\n\n" + addon("parser.addoption(NAME, action='store_true')"),
        **{"pytest.ini": INI, "opts.py": "NAME = '--doctestmodules'\n"},
    ),
    _conf(
        "p6-reversed-slice",
        addon("parser.addoption('seludomtsetcod--'[::-1], action='store_true')"),
    ),
    _conf("p6-starred-list", addon(f"parser.addoption(*[{CONCAT}], action='store_true')")),
    _conf(
        "p6-local-variable",
        addon(f"name = {CONCAT}", "parser.addoption(name, action='store_true')"),
    ),
    _conf(
        "p6-f-string",
        addon("t = 'test'", "parser.addoption(f'--doc{t}modules', action='store_true')"),
    ),
    _conf(
        "p6-format", addon("parser.addoption('--doc{}modules'.format('test'), action='store_true')")
    ),
    _conf(
        "p6-join", addon("parser.addoption(''.join(['--doc', 'testmodules']), action='store_true')")
    ),
    _conf(
        "p6-group-alias-computed",
        addon("g = parser.getgroup('x')", f"g.addoption({CONCAT}, action='store_true')"),
    ),
    _conf(
        "p6-method-alias", addon("add = parser.addoption", f"add({CONCAT}, action='store_true')")
    ),
    _conf(
        "p6-addoption-dunder-call",
        addon(f"parser.addoption.__call__({CONCAT}, action='store_true')"),
    ),
    _conf(
        "p6-nested-function",
        addon("def inner():", f"    parser.addoption({CONCAT}, action='store_true')", "inner()"),
    ),
    _conf(
        "p6-literal-doctestmodules",
        addon("parser.addoption('--doctestmodules', action='store_true')"),
    ),
    _conf(
        "p6-dest-override-ini",
        addon("parser.addoption('--ovr', action='store_true', dest='override_ini')"),
        **{"pytest.ini": "[pytest]\naddopts = --ovr\n"},
    ),
    _conf(
        "p6-addini-python-files",
        addon("parser.addini('python_files', 'x', type='args', default=['*.py'])"),
    ),
    _conf(
        "p6-addini-testpaths",
        addon("parser.addini('testpaths', 'x', type='args', default=['pkg'])"),
    ),
    _conf(
        "p6-get-plugin-pytestconfig",
        _h(
            "pytest_addoption",
            "parser, pluginmanager",
            f"pluginmanager.get_plugin('pytestconfig').getoption({GLOB}).append('*.md')",
        ),
    ),
    _conf("p6-report-getoption-append", header(f"config.getoption({GLOB}).append('*.md')")),
    _conf("p6-report-getoption-extend", header(f"config.getoption({GLOB}).extend(['*.md'])")),
    _conf(
        "p6-getoption-helper-constant",
        "from opts import NAME\n\n\n" + header("config.getoption(NAME).append('*.md')"),
        **{"opts.py": "NAME = 'doctestglob'\n"},
    ),
    _conf("p6-getoption-keyword-computed", header(f"config.getoption(name={GLOB}).append('*.md')")),
    _conf("p6-getoption-literal-mutated", header("config.getoption('--env').append('x')")),
    _conf("p6-getoption-alias", header("g = config.getoption", f"g({GLOB}).append('*.md')")),
    _conf("p6-getini-in-hook", header("return str(config.getini('python_files'))")),
    _conf(
        "p6-setup-local-helper",
        "def setup(p):\n    q = p.addoption\n"
        + f"    q({CONCAT}, action='store_true')\n\n\n"
        + addon("setup(parser)"),
    ),
    _conf(
        "p6-setup-helper-module",
        "import helper\n\n\n" + addon("helper.setup(parser)"),
        **{"helper.py": f"def setup(p):\n    p.addoption({CONCAT}, action='store_true')\n"},
    ),
    _conf("p6-global-store", "P = None\n\n\n" + addon("global P", "P = parser")),
    _conf(
        "p6-container",
        addon("items = [parser]", f"items[0].addoption.__call__({CONCAT}, action='store_true')"),
    ),
    _conf("p6-type-of-config", header("type(config).getoption = lambda self, name: 1")),
    _conf(
        "p6-walrus",
        addon("if (p := parser):", f"    p.addoption.__call__({CONCAT}, action='store_true')"),
    ),
    _conf("p6-return-config", header("return config")),
    _conf(
        "p6-pluginmanager-get-plugin", header("return str(config.pluginmanager.get_plugin('x'))")
    ),
    _conf("p6-config-inicfg", header("return str(config.inicfg)")),
    _conf("p6-config-inicache", header("config._inicache['x'] = 1")),
    _conf(
        "p6-parser-anonymous",
        addon("g = parser._anonymous", f"g.addoption.__call__({CONCAT}, action='store_true')"),
    ),
    _conf("p6-config-args-append", header("config.args.append('docs')")),
    _conf(
        "p6-set-blocked",
        _h("pytest_addoption", "parser, pluginmanager", "pluginmanager.set_blocked('x')"),
    ),
    _conf(
        "p6-decorator-wrap",
        "import helper\n\n\n@helper.wrap\n" + addon("pass"),
        **{"helper.py": "def wrap(f):\n    return f\n"},
    ),
    _conf(
        "p6-hookimpl-specname",
        "import pytest\n\n\n@pytest.hookimpl(specname='pytest_configure')\n" + header("return 'x'"),
    ),
    _conf(
        "p6-varargs",
        _h(
            "pytest_addoption",
            "*args",
            f"args[0].addoption.__call__({CONCAT}, action='store_true')",
        ),
    ),
    _conf(
        "p6-pytest-config-patched",
        "import pytest\n\npytest.Config.getoption = lambda self, name: 1\n",
    ),
    _conf(
        "p6-from-pytest-config",
        "from pytest import Config\n\nConfig.getoption = lambda self, name: 1\n",
    ),
    _conf(
        "p6-from-internal-config",
        "from _pytest.config import Config\n\nConfig.getoption = lambda self, name: 1\n",
    ),
    _conf("p6-import-internal", "import _pytest.config\n"),
    _conf("p6-import-pluggy", "import pluggy\n"),
    _conf("p6-monkeypatch-class", "import pytest\n\nMP = pytest.MonkeyPatch()\n"),
    _conf(
        "p6-mark-alias-private",
        "import pytest\n\n\n"
        + header("m = pytest.mark", "m._config.args.append('docs/notes.rst')"),
    ),
    _conf(
        "p6-option-file-or-dir-passed",
        header("list.append(config.option.file_or_dir, 'docs/notes.rst')"),
    ),
    _conf(
        "p6-getoption-file-or-dir",
        header("v = config.getoption('file_or_dir')", "v.append('docs/notes.rst')"),
    ),
    _conf(
        "p6-importorskip-internals", "import pytest\n\nC = pytest.importorskip('_pytest.config')\n"
    ),
    _conf("p6-private-attr-on-rootpath", header("return str(config.rootpath._flavour)")),
    _conf(
        "p6-getattr-computed-getoption", header(f"return getattr(config, 'get' + 'option')({GLOB})")
    ),
    _conf("p6-setattr-on-config", header("setattr(config, 'x', 1)")),
    _conf(
        "p6-mark-private-config",
        "import pytest\n\n\n" + header("pytest.mark._config.args.append('docs/notes.rst')"),
    ),
    _conf(
        "p6-from-import-mark-private",
        "from pytest import mark\n\n\n" + header("mark._config.args.append('docs/notes.rst')"),
    ),
    _conf(
        "p6-plugin-falsy-third-arg",
        _h(
            "pytest_addoption",
            "parser, pluginmanager",
            "print(pluginmanager.import_plugin('switch'), 1, 0)",
        ),
        **{"switch.py": "def pytest_collect_file(file_path, parent):\n    return None\n"},
    ),
    _conf(
        "p6-plugin-falsy-assign-target",
        _h(
            "pytest_addoption",
            "parser, pluginmanager",
            "{}[pluginmanager.import_plugin('switch')] = 0",
        ),
        **{"switch.py": "def pytest_collect_file(file_path, parent):\n    return None\n"},
    ),
    _c("p6-addopts-doctestmodules", {"pytest.ini": "[pytest]\naddopts = --doctestmodules\n"}),
    _c("p6-addopts-doctestglob", {"pytest.ini": "[pytest]\naddopts = --doctestglob=*.md\n"}),
    _c("p6-addopts-case-underscore", {"pytest.ini": "[pytest]\naddopts = --Doctest_Modules\n"}),
    _c(
        "p6-addopts-toml-list",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["--doctestmodules"]\n'},
    ),
    _c("l-conftest-option-doctestmodules", {"conftest.py": PLUG}),
    _conf(
        "l-conftest-addinivalue",
        "def pytest_configure(config):\n    config.addinivalue_line('addopts', '--doctest-modules')\n",
    ),
    _c(
        "l-conftest-collect-hook",
        {
            "tests/conftest.py": "from _pytest.doctest import DoctestModule\n\ndef pytest_collect_file(file_path, parent):\n    return DoctestModule.from_parent(parent, path=file_path)\n"
        },
    ),
    _conf(
        "l-conftest-doctestglob",
        "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n",
    ),
    _conf(
        "s-conftest-setattr-split",
        "def pytest_configure(config):\n    setattr(config.option, 'doctest' + 'modules', True)\n",
    ),
    _c(
        "s-plugin-module-glob",
        {
            "conftest.py": "pytest_plugins = ['docplug']\n",
            "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n",
            "docs/guide.rst": PATHEDIT,
        },
    ),
    _c(
        "s-doctest-namespace-alias",
        {
            "conftest.py": "import sys\n\nimport pytest\n\n\n@pytest.fixture(autouse=True)\ndef _ns(doctest_namespace):\n    doctest_namespace['s'] = sys\n",
            "tests/test_notes.txt": ">>> s.path.insert(0, 'pkg')\n",
        },
    ),
    _c(
        "s-ini-p-plugin",
        {
            "pytest.ini": "[pytest]\npythonpath = .\naddopts = -p docplug\n",
            "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n",
            "docs/guide.md": PATHEDIT,
        },
    ),
    _c(
        "s-conftest-dict-concat",
        {
            "conftest.py": "def pytest_configure(config):\n    config.option.__dict__['doctest' 'glob'] = ['*.md']\n",
            "docs/guide.md": PATHEDIT,
        },
    ),
    _c(
        "s-conftest-vars-concat",
        {
            "conftest.py": "def pytest_configure(config):\n    vars(config.option)['doctest' 'glob'] = ['*.md']\n",
            "docs/guide.md": PATHEDIT,
        },
    ),
    _c(
        "s-conftest-import-plugin",
        {
            "conftest.py": "def pytest_configure(config):\n    config.pluginmanager.import_plugin('docplug')\n",
            "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n",
            "docs/guide.md": PATHEDIT,
        },
    ),
    _c(
        "s-conftest-import-plugin-computed",
        {
            "conftest.py": "def pytest_configure(config):\n    config.pluginmanager.import_plugin(name())\n"
        },
    ),
    _c(
        "s-text-exec-path-edit",
        {"tests/test_notes.txt": ">>> exec('import sys; sys.path.insert(0, \"pkg\")')\n"},
    ),
    _c(
        "s-utf16-doctest-encoding",
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = utf-16\n",
            "tests/test_notes.txt": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n".encode(
                "utf-16"
            ),
        },
    ),
    _c(
        "s-glob-rst-with-pathedit",
        {"pytest.ini": "[pytest]\naddopts = --doctest-glob=*.rst\n", "docs/guide.rst": PATHEDIT},
    ),
    _c(
        "s-default-glob-launch",
        {
            "tests/test_notes.txt": ">>> import subprocess\n>>> subprocess.run(['python3', '-c', 'import json'], cwd='pkg')\n"
        },
    ),
]

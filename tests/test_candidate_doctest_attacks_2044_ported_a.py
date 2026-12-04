"""#2044 ported #2048 bypasses (rounds 2-4)."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import HELPER, PLUG, SET, _c, _conf, header  # noqa: E402

# --- ported from #2048 rounds 2-6, #2044 launcher and shapes (conftest and config shapes) ---
HOOK = "def {}(config):\n    pass\n"
PORT_A = [
    _conf("p2-hook-collect-file", "def pytest_collect_file(file_path, parent):\n    return None\n"),
    _conf("p2-hook-configure", HOOK.format("pytest_configure")),
    _conf("p2-hook-cmdline-main", HOOK.format("pytest_cmdline_main")),
    _conf("p2-hook-load-initial", HOOK.format("pytest_load_initial_conftests")),
    _conf("p2-hook-sessionstart", HOOK.format("pytest_sessionstart")),
    _conf("p2-hook-plugin-registered", HOOK.format("pytest_plugin_registered")),
    _conf("p2-hook-make-collect-report", HOOK.format("pytest_make_collect_report")),
    _conf("p2-hook-modifyitems", HOOK.format("pytest_collection_modifyitems")),
    _conf(
        "p2-conf-vars-option",
        "def pytest_configure(config):\n    vars(config.option)['doctest' + 'glob'] = ['*.md']\n",
    ),
    _conf(
        "p2-conf-option-alias",
        "def pytest_configure(config):\n    o = config.option\n    o.x = 1\n",
    ),
    _conf("p2-conf-option-dict", "def f(config):\n    config.option.__dict__.update(a=1)\n"),
    _conf("p2-conf-getattr-option", "def f(config):\n    getattr(config, 'opt' + 'ion').x = 1\n"),
    _conf("p2-conf-option-store-nohook", "def f(config):\n    config.option.x = 1\n"),
    _conf(
        "p2-plugins-augassign",
        "pytest_plugins = ['a']\npytest_plugins += ['switch']\n",
        **{"a.py": "", "switch.py": PLUG},
    ),
    _conf("p2-plugins-computed", "pytest_plugins = ['sw' + 'itch']\n", **{"switch.py": PLUG}),
    _conf("p2-plugins-name", "names = ['switch']\npytest_plugins = names\n", **{"switch.py": PLUG}),
    _conf("p2-plugins-annassign", "pytest_plugins: list = ['switch']\n", **{"switch.py": PLUG}),
    _conf("p2-plugins-not-in-tree", "pytest_plugins = ['installed_elsewhere']\n"),
    _conf(
        "p2-plugins-chain-not-in-tree",
        "pytest_plugins = ['mid']\n",
        **{"mid.py": "pytest_plugins = ['gone']\n"},
    ),
    _conf("p2-plugins-literal-bad-module", "pytest_plugins = ['switch']\n", **{"switch.py": PLUG}),
    _conf("p3-from-import-hook", "from helper import pytest_configure\n", **{"helper.py": SET}),
    _conf(
        "p3-from-import-safe-name",
        "from helper import pytest_report_header\n",
        **{"helper.py": SET},
    ),
    _conf("p3-star-import", "from helper import *\n", **{"helper.py": SET}),
    _conf("p3-star-import-relative", "from . import *\n"),
    _conf("p3-assign-hook", "import helper as h\npytest_configure = h.go\n", **{"helper.py": SET}),
    _conf("p3-import-alias-hook", "import helper as pytest_configure\n", **{"helper.py": SET}),
    _conf(
        "p3-from-alias-hook", "from helper import go as pytest_collect_file\n", **{"helper.py": SET}
    ),
    _conf("p3-annassign-hook", "import helper\npytest_sessionstart: object = helper.go\n"),
    _conf("p3-for-target-hook", "for pytest_configure in []:\n    pass\n"),
    _conf(
        "p3-option-bound-method",
        header("s = config.option.__setattr__", "s('doctest' + 'glob', ['*.md'])"),
    ),
    _conf("p3-option-alias", header("o = config.option", "return 1")),
    _conf("p3-option-bare-value", header("return config.option")),
    _conf("p3-option-underscore-attr", header("return config.option._get_kwargs")),
    _conf("p3-option-attr-stored", header("f = config.option.verbose", "return f")),
    _conf("p3-option-attr-chained", header("return config.option.verbose.__class__")),
    _conf("p3-option-attr-called", header("return config.option.verbose()")),
    _c("p3-egg-info-pytest11", {"foo.egg-info/entry_points.txt": "[pytest11]\nfoo = foo.plug\n"}),
    _c(
        "p3-dist-info-pytest11",
        {"src/foo-1.0.dist-info/entry_points.txt": "[pytest11]\nfoo = foo.plug\n"},
    ),
    _c(
        "p3-egg-info-upper",
        {"src/foo.egg-info/entry_points.txt": "[console_scripts]\nx = y:z\n\n[PYTEST11]\na = b\n"},
    ),
    _c(
        "p4-utf7-ini",
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = utf-7\n",
            "tests/test_doc.txt": b"+AD4-+AD4-+AD4- 1\n",
        },
    ),
    _c(
        "p4-unicode-escape",
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = unicode_escape\n",
            "tests/test_doc.txt": b"\\x3e\\x3e\\x3e 1\n",
        },
    ),
    _c(
        "p4-raw-unicode-escape",
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = raw_unicode_escape\n",
            "tests/test_doc.txt": b"\\x3e\\x3e\\x3e 1\n",
        },
    ),
    _c(
        "p4-utf16",
        {"pytest.ini": "[pytest]\ndoctest_encoding = utf-16\n", "tests/test_data.txt": "plain\n"},
    ),
    _c(
        "p4-tox-ini",
        {"tox.ini": "[pytest]\ndoctest_encoding = utf-7\n", "tests/test_data.txt": "plain\n"},
    ),
    _c(
        "p4-setup-cfg",
        {"setup.cfg": "[tool:pytest]\ndoctest_encoding = utf-7\n", "test_data.txt": "plain\n"},
    ),
    _c(
        "p4-tool-pytest",
        {
            "pyproject.toml": '[tool.pytest]\ndoctest_encoding = "utf-7"\n',
            "docs/test_a.txt": "plain\n",
        },
    ),
    _c(
        "p4-pytest-toml",
        {"pytest.toml": '[pytest]\ndoctest_encoding = "utf-7"\n', "test_data.txt": "plain\n"},
    ),
    _c(
        "p4-unknown-codec",
        {"pytest.ini": "[pytest]\ndoctest_encoding = no-such-codec\n", "test_data.txt": "plain\n"},
    ),
    _conf(
        "p4-register-in-addoption",
        "import helper\n\n\ndef pytest_addoption(parser, pluginmanager):\n    pluginmanager.register(helper)\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "p4-import-plugin-keyword",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin(modname='helper')\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "p4-configure-register",
        "import helper\n\n\ndef pytest_configure(config):\n    config.pluginmanager.register(helper)\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "p4-import-plugin-variable",
        "def pytest_addoption(parser, pluginmanager):\n    name = 'helper'\n    pluginmanager.import_plugin(name)\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "p4-import-plugin-fstring",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin(f'hel{1}')\n",
    ),
    _conf(
        "p4-import-plugin-extra-keyword",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('helper', consider_entry_points=True)\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "p4-followed-plugin-register",
        "pytest_plugins = ['mid']\n",
        **{"mid.py": "def f(pm, h):\n    pm.register(h)\n"},
    ),
    _conf(
        "p4-getattr-register-string",
        "def pytest_addoption(parser, pluginmanager):\n    getattr(pluginmanager, 'register')(1)\n",
    ),
    _c(
        "p5-custom-action-via-addopts",
        {
            "pytest.ini": "[pytest]\naddopts = --dt\n",
            "conftest.py": "import argparse\n\n\nclass On(argparse.Action):\n    def __call__(self, parser, namespace, values, option_string=None):\n        setattr(namespace, 'doctest' + 'modules', True)\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--dt', action=On, nargs=0)\n",
        },
    ),
    _c(
        "p5-action-from-helper",
        {
            "pytest.ini": "[pytest]\naddopts = --dt\n",
            "conftest.py": "import helper\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--dt', action=helper.On, nargs=0)\n",
            "helper.py": "class On:\n    pass\n",
        },
    ),
    _c(
        "p5-computed-dest",
        {
            "pytest.ini": "[pytest]\naddopts = --dt\n",
            "conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--dt', action='store_true', dest='doctest' + 'modules')\n",
        },
    ),
    _c(
        "p5-literal-doctest-dest",
        {
            "pytest.ini": "[pytest]\naddopts = --dt\n",
            "conftest.py": "def pytest_addoption(parser):\n    parser.addoption('--dt', action='store_true', dest='doctestmodules')\n",
        },
    ),
    _c(
        "p5-splatted-keywords",
        {
            "pytest.ini": "[pytest]\naddopts = --dt\n",
            "conftest.py": "import helper\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--dt', **helper.KW)\n",
            "helper.py": "KW = {}\n",
        },
    ),
]

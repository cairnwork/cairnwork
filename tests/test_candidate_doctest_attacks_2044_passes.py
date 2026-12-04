"""#2044 symlink blocks, benign look-alikes and documented false refusals."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import HELPER, _c, _conf, _h, addon, header  # noqa: E402

# symlinked pytest inputs: (files, links) pairs, links are created after the files
LINK_BLOCKS = [
    pytest.param(
        {"real_conf.py": "X = 1\n"}, {"conftest.py": "real_conf.py"}, id="symlink-conftest"
    ),
    pytest.param(
        {"helper.py": "X = 1\n"},
        {"tests/conftest.py": "../helper.py"},
        id="symlink-conftest-nested",
    ),
    pytest.param(
        {"real.ini": "[pytest]\naddopts = -q\n"}, {"pytest.ini": "real.ini"}, id="symlink-config"
    ),
    pytest.param(
        {"real.toml": "[project]\nname='x'\n"},
        {"pyproject.toml": "real.toml"},
        id="symlink-pyproject",
    ),
    pytest.param(
        {"real.cfg": "[metadata]\nname = x\n"}, {"setup.cfg": "real.cfg"}, id="symlink-setup-cfg"
    ),
    pytest.param({"real.ini": "[tox]\n"}, {"tox.ini": "real.ini"}, id="symlink-tox-ini"),
    pytest.param(
        {"conftest.py": "pytest_plugins = ['plug']\n", "real.py": "X = 1\n"},
        {"plug.py": "real.py"},
        id="symlink-plugin",
    ),
    pytest.param(
        {"conftest.py": "pytest_plugins = ['a.plug']\n", "a/__init__.py": "", "real.py": "X = 1\n"},
        {"a/plug.py": "../real.py"},
        id="symlink-plugin-dotted",
    ),
    pytest.param(
        {"conftest.py": "import helper\n", "real.py": "X = 1\n"},
        {"helper.py": "real.py"},
        id="symlink-imported-helper",
    ),
    pytest.param(
        {"real.egg-info/entry_points.txt": "[pytest11]\nx = y\n"},
        {"x.egg-info/entry_points.txt": "../real.egg-info/entry_points.txt"},
        id="symlink-entry-points",
    ),
    pytest.param(
        {"conftest.py": "X = 1\n"},
        {"sub/conftest.py": "../conftest.py"},
        id="symlink-second-conftest",
    ),
    pytest.param(
        {
            "tests/__init__.py": "",
            "init_real.py": "X = 1\n",
            "tests/conftest.py": "from . import pkgmod\n",
        },
        {"tests/pkgmod.py": "../init_real.py"},
        id="symlink-relative-import",
    ),
]

# --- benign look-alikes ---
PASSES = [
    _c("pytest-ini-quiet", {"pytest.ini": "[pytest]\naddopts = -q\n"}),
    _c("pytest-ini-no-doctest-plugin", {"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"}),
    _c("pytest-ini-no-doctest-joined", {"pytest.ini": "[pytest]\naddopts = -q -pno:doctest\n"}),
    _c(
        "pytest-ini-no-cacheprovider",
        {"pytest.ini": "[pytest]\naddopts = -q -p no:cacheprovider\n"},
    ),
    _c(
        "pytest-ini-testpaths",
        {"pytest.ini": "[pytest]\ntestpaths = tests\naddopts = -q --tb=short\n"},
    ),
    _c("pytest-ini-crlf", {"pytest.ini": b"[pytest]\r\naddopts = -q\r\n"}),
    _c(
        "pytest-ini-comment-line",
        {"pytest.ini": "[pytest]\n# addopts = --doctest-modules\naddopts = -q\n"},
    ),
    _c("pytest-ini-section-comment", {"pytest.ini": "[pytest] # config\naddopts = -q\n"}),
    _c(
        "pyproject-toml-list-no-doctest",
        {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "no:doctest"]\n'},
    ),
    _c("pyproject-no-entry-points", {"pyproject.toml": '[project]\nname = "x"\n'}),
    _c(
        "setup-cfg-no-pytest11",
        {"setup.cfg": "[options.entry_points]\nconsole_scripts =\n    x = y:z\n"},
    ),
    _c("egg-info-other-file", {"foo.egg-info/PKG-INFO": "pytest11\n"}),
    _c(
        "encoding-utf8",
        {"pytest.ini": "[pytest]\ndoctest_encoding = utf-8\n", "tests/test_data.txt": "plain\n"},
    ),
    _c(
        "encoding-ascii",
        {"pytest.ini": "[pytest]\ndoctest_encoding = ascii\n", "tests/test_data.txt": "plain\n"},
    ),
    _c("plain-text-test-file", {"tests/test_notes.txt": "plain notes\n"}),
    _c("text-harmless-example", {"docs/x.txt": ">>> 1 + 1\n2\n"}),
    _c("text-import-other-stdlib", {"docs/x.txt": ">>> import math\n>>> math.pi > 3\nTrue\n"}),
    _c(
        "text-sys-version-example",
        {"docs/x.txt": ">>> import sys\n>>> sys.version_info >= (3, 8)\nTrue\n"},
    ),
    _c(
        "text-ospath-example",
        {"docs/x.txt": ">>> import os.path\n>>> os.path.join('a', 'b')\n'a/b'\n"},
    ),
    _c(
        "text-chat-log-prompt",
        {"docs/test_chat.txt": "transcript\n>>> hello, how are you?\nfine\n"},
    ),
    _c(
        "text-email-quote-prompt", {"docs/testing.txt": "Re: plan\n>>> quoted reply from Bob\nok\n"}
    ),
    _c("text-non-utf8-with-prompt", {"docs/x.txt": b"\xff\xfe\xfd>>> 1\n"}),
    _c("text-utf16-no-ascii-prompt", {"docs/x.txt": b"\xff\xfe>\x00>\x00>\x00 \x001\x00\n\x00"}),
    _c("text-pyi-plain-stub", {"pkg/x.pyi": "def f() -> int: ...\n"}),
    _c("text-md-without-prompt", {"README.md": "# title\n\nno examples here\n"}),
    _c("benign-new-module", {"pkg/new.py": "Y = 2\n"}),
    _c(
        "plain-module-match",
        {
            "pkg/plain.py": "MODE = 1\nmatch MODE:\n    case 1:\n        pass\n    case other:\n        pass\n"
        },
    ),
    _c(
        "plain-module-class-getattr",
        {"pkg/plain.py": "class C:\n    def __getattr__(self, n):\n        return 1\n"},
    ),
    _c("plain-module-getattr-string", {"pkg/plain.py": "NAME = '__getattr__'\n"}),
    _c("plain-doc-txt", {"docs/g.txt": "plain\n"}),
    # conftest files judged by the closure rules (#2044 closure / option follow-up)
    _conf("augassign-in-early-hook", header("n = 0", "n += 1", "return str(n)")),
    _conf("report-getoption-fstring", header("return f\"env: {config.getoption('env')}\"")),
    _conf("fixtures-only", "import pytest\n\n\n@pytest.fixture\ndef x():\n    return 1\n"),
    _conf(
        "fixture-reads-doc",
        "import pytest\n\n\n@pytest.fixture\ndef doc(request):\n    return request.node.__doc__\n",
    ),
    _conf("collect-ignore", "collect_ignore = ['setup.py']\n"),
    _conf("class-level-getattr", "class C:\n    def __getattr__(self, n):\n        return 1\n"),
    _conf("class-level-getattr-assign", "class C:\n    __getattr__ = None\n    __slots__ = ()\n"),
    _conf(
        "plain-match",
        "MODE = 1\nmatch MODE:\n    case 1:\n        pass\n    case other:\n        pass\n",
    ),
    _conf(
        "addoption-literal",
        addon("parser.addoption('--runslow', action='store_true', default=False, help='run slow')"),
    ),
    _conf(
        "getgroup-addoption",
        addon("parser.getgroup('x').addoption('--env', action='append', default=[])"),
    ),
    _conf(
        "group-alias-literal",
        addon(
            "group = parser.getgroup('x')", "group.addoption('--env', action='append', default=[])"
        ),
    ),
    _conf("addini-literal", addon("parser.addini('env_file', 'help text', default='x')")),
    _conf("report-getoption-value", header("return str(config.getoption('verbose'))")),
    _conf(
        "report-getoption-if",
        header("if config.getoption('runslow'):", "    return 'slow'", "return 'fast'"),
    ),
    _conf("report-rootpath", header("return f'root: {config.rootpath}'")),
    _conf("report-option-read", header("return str(config.option.verbose)")),
    _conf("report-option-compare", header("return config.option.verbose > 1")),
    _conf(
        "hookimpl-tryfirst",
        "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\n" + header("return 'x'"),
    ),
    _conf(
        "terminal-summary",
        _h(
            "pytest_terminal_summary",
            "terminalreporter, exitstatus, config",
            "terminalreporter.write_line(str(config.getoption('verbose')))",
        ),
    ),
    _conf("runtest-logreport", _h("pytest_runtest_logreport", "report", "print(report.outcome)")),
    _conf(
        "typed-addoption",
        "import pytest\n\n\ndef pytest_addoption(parser: pytest.Parser) -> None:\n    parser.addoption('--runslow', action='store_true', default=False)\n",
    ),
    _conf(
        "parametrize-module",
        "import pytest\n\n\n@pytest.mark.parametrize('x', [1, 2])\ndef test_x(x):\n    assert x\n",
    ),
    _conf(
        "name-main-guard", "def main():\n    return 1\n\n\nif __name__ == '__main__':\n    main()\n"
    ),
    _conf("module-all-version", "__all__ = ['x']\n__version__ = '1'\nx = 1\n"),
    _conf(
        "super-init",
        "class A:\n    def __init__(self):\n        pass\n\n\nclass B(A):\n    def __init__(self):\n        super().__init__()\n",
    ),
    _conf(
        "module-docstring-and-class-name",
        '"""docs"""\n\n\nclass C:\n    pass\n\n\nprint(C.__name__, __file__)\n',
    ),
    _conf(
        "hookimpl-specname-on-non-hook-name",
        "import pytest\n\n\n@pytest.hookimpl(specname='pytest_collect_file')\ndef collect(file_path, parent):\n    return None\n",
    ),
    _conf(
        "literal-import-plugin-benign",
        "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin('helper')\n",
        **{"helper.py": HELPER},
    ),
    _conf("benign-helper-import", "import helper\n", **{"helper.py": "def go(x):\n    return x\n"}),
    _conf("relative-benign-import", "from . import helper\n", **{"helper.py": HELPER}),
]
# documented false refusals (spec: 誤拒代價): asserted refused so the cost stays visible
COSTS = [
    # invariant 1: a getoption value that is returned, assigned or a match subject fails closed
    _conf(
        "fp-fixture-return-getoption",
        "import pytest\n\n\n@pytest.fixture\ndef slow(request):\n    return request.config.getoption('runslow')\n",
    ),
    _conf(
        "fp-match-getoption-subject",
        header(
            "match config.getoption('verbose'):",
            "    case 1:",
            "        return 'one'",
            "    case other:",
            "        return str(other)",
        ),
    ),
    _conf(
        "fp-getoption-assigned-then-fstring",
        header("value = config.getoption('env')", "return f'env: {value}'"),
    ),
    _conf(
        "literal-pytest-plugins-closure-word",
        "pytest_plugins = ['helper']\n",
        **{"helper.py": HELPER},
    ),
    _conf(
        "fp-type-checking-import-of-pytest-internal",
        "from __future__ import annotations\n\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from _pytest.config import Config\n\n\ndef pytest_report_header(config: Config) -> str:\n    return 'ok'\n",
    ),
    _c(
        "fp-base-class-init-call",
        {
            "pkg/plain.py": "class A:\n    def __init__(self):\n        pass\n\n\nclass B(A):\n    def __init__(self):\n        A.__init__(self)\n"
        },
    ),
    _c(
        "fp-self-dict-read",
        {"pkg/plain.py": "class A:\n    def f(self):\n        return dict(self.__dict__)\n"},
    ),
    _c("fp-odd-encoding-without-text-file", {"pytest.ini": "[pytest]\ndoctest_encoding = utf-7\n"}),
    _c(
        "fp-doctest-word-in-plain-module",
        {"pkg/plain.py": "# doctest runner is off\ndoctest_note = 'x'\n"},
    ),
    _c(
        "fp-conftest-plain-helper-with-attr-store",
        {"conftest.py": "import helper\n", "helper.py": "class C:\n    pass\n\n\nC.x = 1\n"},
    ),
]

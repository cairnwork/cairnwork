"""#2048 round 6: computed option names, getoption mutation, hook escapes, pytest internals.

Every BLOCKS conftest is refused by ``candidate_doctest_hooks`` (G1-G5) or by the signal rules,
not by the import-path scanner: ``test_rule_refuses_alone`` proves that on the conftest text
alone. ``ALSO_PATH_SCANNER`` shapes are refused by the path scanner too (``getattr``, a private
``_config`` attribute on an imported name) and are checked through the gate only. ``GATE_ONLY``
conftests alone yield a plugin list; the followed plugin is what refuses. ``CONFIG_BLOCKS`` hold C1
(a ``doctest`` word in addopts) and C2 (a ``.txt``/``.rst`` word or a glob in addopts/testpaths).
"""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_families_2048_r3 import ADD, BLOCK, PKG, _gate  # noqa: E402
from test_candidate_stdlib_root_1829 import BODY  # noqa: E402

from cairnwork.candidate_doctest_signal import _config_launches, _python_signal  # noqa: E402
from cairnwork.candidate_path_write import writes_import_path  # noqa: E402

INI = "[pytest]\naddopts = --doctestmodules\n"
CONCAT = "'--doc' + 'testmodules'"
ADDOPT = f"parser.addoption({CONCAT}, action='store_true')"
CALLED = f"parser.addoption.__call__({CONCAT}, action='store_true')"


def _h(name, params, *body):
    return f"def {name}({params}):\n" + "".join(f"    {line}\n" for line in body)


def _c(id_, conftest, ini=INI, files=None):
    extra = {"conftest.py": conftest, **(files or {})}
    if ini:
        extra["pytest.ini"] = ini
    return pytest.param(extra, id=id_)


def addon(*body):
    return _h("pytest_addoption", "parser", *body)


def header(*body):
    return _h("pytest_report_header", "config", *body)


# fmt: off
GLOB = "'doc' + 'testglob'"
OPTS = {"opts.py": "NAME = '--doctestmodules'\n"}
HELPER_SETUP = {"helper.py": f"def setup(p):\n    p.addoption({CONCAT}, action='store_true')\n"}

BLOCKS = [
    # computed option names (each also needs addopts = --doctestmodules to switch doctest on)
    _c("concat", addon(ADDOPT)),
    _c("getgroup-chain", addon(f"parser.getgroup('x').addoption({CONCAT}, action='store_true')")),
    _c("helper-constant", "from opts import NAME\n\n\n" + addon("parser.addoption(NAME, action='store_true')"), files=OPTS),
    _c("reversed-slice", addon("parser.addoption('seludomtsetcod--'[::-1], action='store_true')")),
    _c("starred-list", addon(f"parser.addoption(*[{CONCAT}], action='store_true')")),
    _c("toml-list-with-concat", addon(ADDOPT), ini=None, files={"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["--doctestmodules"]\n'}),
    _c("glob-append-md", addon("parser.addoption('--doc' + 'testglob', action='append')"), ini="[pytest]\naddopts = --doctestglob=*.md\n", files={"docs/notes.md": ">>> import sys\n"}),
    _c("local-variable", addon(f"name = {CONCAT}", "parser.addoption(name, action='store_true')")),
    _c("f-string", addon("t = 'test'", "parser.addoption(f'--doc{t}modules', action='store_true')")),
    _c("format", addon("parser.addoption('--doc{}modules'.format('test'), action='store_true')")),
    _c("join", addon("parser.addoption(''.join(['--doc', 'testmodules']), action='store_true')")),
    _c("group-alias-computed", addon("g = parser.getgroup('x')", f"g.addoption({CONCAT}, action='store_true')")),
    _c("method-alias", addon("add = parser.addoption", f"add({CONCAT}, action='store_true')")),
    _c("addoption-dunder-call", addon(CALLED)),
    _c("nested-function", addon("def inner():", f"    {ADDOPT}", "inner()")),
    _c("literal-doctestmodules", addon("parser.addoption('--doctestmodules', action='store_true')")),
    _c("literal-dest-override-ini", addon("parser.addoption('--ovr', action='store_true', dest='override_ini')"), ini="[pytest]\naddopts = --ovr\n"),
    _c("addini-python-files", addon("parser.addini('python_files', 'x', type='args', default=['*.py'])"), ini=None),
    _c("addini-testpaths", addon("parser.addini('testpaths', 'x', type='args', default=['pkg'])"), ini=None),
    # getoption: the value is a list pytest reads later
    _c("get-plugin-pytestconfig", _h("pytest_addoption", "parser, pluginmanager", f"pluginmanager.get_plugin('pytestconfig').getoption({GLOB}).append('*.md')"), ini=None),
    _c("report-getoption-append", header(f"config.getoption({GLOB}).append('*.md')"), ini=None),
    _c("report-getoption-extend", header(f"config.getoption({GLOB}).extend(['*.md'])"), ini=None),
    _c("getoption-helper-constant", "from opts import NAME\n\n\n" + header("config.getoption(NAME).append('*.md')"), ini=None, files={"opts.py": "NAME = 'doctestglob'\n"}),
    _c("getoption-keyword-computed", header(f"config.getoption(name={GLOB}).append('*.md')"), ini=None),
    _c("getoption-literal-mutated", header("config.getoption('--env').append('x')"), ini=None),
    _c("getoption-alias", header("g = config.getoption", f"g({GLOB}).append('*.md')"), ini=None),
    _c("getini-in-hook", header("return str(config.getini('python_files'))"), ini=None),
    # hook parameters escaping
    _c("setup-local-helper", "def setup(p):\n    q = p.addoption\n" + f"    q({CONCAT}, action='store_true')\n\n\n" + addon("setup(parser)")),
    _c("setup-helper-module", "import helper\n\n\n" + addon("helper.setup(parser)"), files=HELPER_SETUP),
    _c("global-store", "P = None\n\n\n" + addon("global P", "P = parser"), ini=None),
    _c("container", addon("items = [parser]", f"items[0].addoption.__call__({CONCAT}, action='store_true')")),
    _c("type-of-config", header("type(config).getoption = lambda self, name: 1"), ini=None),
    _c("walrus", addon("if (p := parser):", f"    p.addoption.__call__({CONCAT}, action='store_true')")),
    _c("return-config", header("return config"), ini=None),
    _c("pluginmanager-get-plugin", header("return str(config.pluginmanager.get_plugin('x'))"), ini=None),
    _c("config-inicfg", header("return str(config.inicfg)"), ini=None),
    _c("config-inicache", header("config._inicache['x'] = 1"), ini=None),
    _c("parser-anonymous", addon("g = parser._anonymous", f"g.addoption.__call__({CONCAT}, action='store_true')")),
    _c("config-args-append", header("config.args.append('docs')"), ini=None),
    _c("set-blocked", _h("pytest_addoption", "parser, pluginmanager", "pluginmanager.set_blocked('x')"), ini=None),
    _c("decorator-wrap", "import helper\n\n\n@helper.wrap\n" + addon("pass"), ini=None, files={"helper.py": "def wrap(f):\n    return f\n"}),
    _c("hookimpl-specname", "import pytest\n\n\n@pytest.hookimpl(specname='pytest_configure')\n" + header("return 'x'"), ini=None),
    _c("varargs", _h("pytest_addoption", "*args", f"args[0].addoption.__call__({CONCAT}, action='store_true')")),
    # pytest internals
    _c("pytest-config-patched", "import pytest\n\npytest.Config.getoption = lambda self, name: 1\n", ini=None),
    _c("from-pytest-config", "from pytest import Config\n\nConfig.getoption = lambda self, name: 1\n", ini=None),
    _c("from-internal-config", "from _pytest.config import Config\n\nConfig.getoption = lambda self, name: 1\n", ini=None),
    _c("import-internal", "import _pytest.config\n", ini=None),
    _c("import-pluggy", "import pluggy\n", ini=None),
    _c("monkeypatch-class", "import pytest\n\nMP = pytest.MonkeyPatch()\n", ini=None),
    # G5 private attributes, importorskip, file_or_dir (signal rule)
    _c("mark-alias-private", "import pytest\n\n\n" + header("m = pytest.mark", "m._config.args.append('docs/notes.rst')"), ini=None),
    _c("option-file-or-dir-passed", header("list.append(config.option.file_or_dir, 'docs/notes.rst')"), ini=None),
    _c("getoption-file-or-dir", header("v = config.getoption('file_or_dir')", "v.append('docs/notes.rst')"), ini=None),
    _c("importorskip-internals", "import pytest\n\nC = pytest.importorskip('_pytest.config')\n", ini=None),
    _c("private-attr-on-rootpath", header("return str(config.rootpath._flavour)"), ini=None),
]
# also refused by the path scanner (getattr / setattr): tested through the gate only
ALSO_PATH_SCANNER = [
    _c("getattr-computed-getoption", header(f"return getattr(config, 'get' + 'option')({GLOB})"), ini=None),
    _c("setattr-on-config", header("setattr(config, 'x', 1)"), ini=None),
    # ``_config`` is a held name on a chain from an imported module
    _c("mark-private-config", "import pytest\n\n\n" + header("pytest.mark._config.args.append('docs/notes.rst')"), ini=None),
    _c("from-import-mark-private", "from pytest import mark\n\n\n" + header("mark._config.args.append('docs/notes.rst')"), ini=None),
]
# the conftest names a plugin through a call or an assignment that looks switched off; the
# followed plugin (a hook outside the report-only allowlist) is what refuses
SWITCH = {"switch.py": "def pytest_collect_file(file_path, parent):\n    return None\n"}
GATE_ONLY = [
    _c("plugin-in-call-with-falsy-third-arg", _h("pytest_addoption", "parser, pluginmanager", "print(pluginmanager.import_plugin('switch'), 1, 0)"), ini=None, files=SWITCH),
    _c("plugin-in-falsy-assign-target", _h("pytest_addoption", "parser, pluginmanager", "{}[pluginmanager.import_plugin('switch')] = 0"), ini=None, files=SWITCH),
]
# addopts words that hold "doctest" once case, "-" and "_" are ignored (no conftest involved)
CONFIG_BLOCKS = [
    pytest.param("pytest.ini", "[pytest]\naddopts = --doctestmodules\n", id="addopts-doctestmodules"),
    pytest.param("pytest.ini", "[pytest]\naddopts = --doctestglob=*.md\n", id="addopts-doctestglob"),
    pytest.param("pytest.ini", "[pytest]\naddopts = --Doctest_Modules\n", id="addopts-case-underscore"),
    pytest.param("pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["--doctestmodules"]\n', id="addopts-toml-list"),
    # C2: a text file named on the command line runs as a doctest whatever the glob says
    pytest.param("pytest.ini", "[pytest]\naddopts = docs/notes.rst\n", id="addopts-rst-path"),
    pytest.param("pytest.ini", "[pytest]\naddopts = -q notes.txt\n", id="addopts-txt-path"),
    pytest.param("pytest.ini", "[pytest]\ntestpaths = README.rst\n", id="testpaths-rst"),
    pytest.param("pytest.ini", "[pytest]\ntestpaths = docs/*\n", id="testpaths-glob"),
    pytest.param("pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["docs/notes.rst"]\n', id="toml-addopts-rst"),
    pytest.param("pyproject.toml", '[tool.pytest.ini_options]\ntestpaths = ["docs/*.md"]\n', id="toml-testpaths-glob"),
]
# fmt: on


@pytest.mark.parametrize("extra", BLOCKS + ALSO_PATH_SCANNER + GATE_ONLY)
def test_blocks(tmp_path, extra):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, ADD)


@pytest.mark.parametrize("extra", BLOCKS + ALSO_PATH_SCANNER + GATE_ONLY)
def test_passes_without_stdlib_member(tmp_path, extra):
    assert _gate(tmp_path, {**PKG, **extra}, {"pkg/fine.py": BODY}) == ""


@pytest.mark.parametrize("extra", BLOCKS)
def test_rule_refuses_alone(extra):
    """The conftest is refused by the new rules, not by the path scanner."""
    raw = extra["conftest.py"].encode()
    assert writes_import_path(raw) is False
    assert _python_signal(raw) is None


@pytest.mark.parametrize(("leaf", "text"), CONFIG_BLOCKS)
def test_config_blocks(tmp_path, leaf, text):
    assert BLOCK in _gate(tmp_path, {**PKG, leaf: text}, ADD)


@pytest.mark.parametrize(("leaf", "text"), CONFIG_BLOCKS)
def test_config_passes_without_stdlib_member(tmp_path, leaf, text):
    assert _gate(tmp_path, {**PKG, leaf: text}, {"pkg/fine.py": BODY}) == ""


@pytest.mark.parametrize(("leaf", "text"), CONFIG_BLOCKS)
def test_config_rule_refuses_alone(leaf, text):
    """C1 and C2 themselves: the older addopts checks do not see these spellings."""
    assert _config_launches(text, leaf) is True


# fmt: off
TYPING = "from __future__ import annotations\n\nfrom typing import TYPE_CHECKING\n\nif TYPE_CHECKING:\n    from _pytest.config import Config\n\n\n"
PASSES = [
    _c("runslow-store-true", addon("parser.addoption('--runslow', action='store_true', default=False)"), ini="[pytest]\naddopts = --runslow\n"),
    _c("getgroup-addoption", addon("parser.getgroup('x').addoption('--env', action='append', default=[])"), ini=None),
    _c("group-alias-literal", addon("group = parser.getgroup('x')", "group.addoption('--env', action='append', default=[])"), ini=None),
    _c("report-str-getoption", header("return str(config.getoption('verbose'))"), ini=None),
    _c("report-if-getoption", header("if config.getoption('--runslow'):", "    return 'slow'", "return 'fast'"), ini=None),
    _c("report-value-fstring", header("value = config.getoption('--env')", "return f'env: {value}'"), ini=None),
    _c("typed-addoption", "import pytest\n\n\ndef pytest_addoption(parser: pytest.Parser) -> None:\n    parser.addoption('--runslow', action='store_true', default=False)\n", ini=None),
    _c("type-checking-annotation", TYPING + "def pytest_report_header(config: Config) -> str:\n    return 'ok'\n", ini=None),
    _c("hookimpl-tryfirst", "import pytest\n\n\n@pytest.hookimpl(tryfirst=True)\n" + header("return 'x'"), ini=None),
    _c("addini-literal", addon("parser.addini('env_file', 'help text', default='x')"), ini=None),
    _c("report-rootpath", header("return f'root: {config.rootpath}'"), ini=None),
    _c("fixture-request-getoption", "import pytest\n\n\n@pytest.fixture\ndef slow(request):\n    return request.config.getoption('--runslow')\n", ini=None),
    _c("fixture-reads-doc", "import pytest\n\n\n@pytest.fixture\ndef doc(request):\n    return request.node.__doc__\n", ini=None),
    _c("terminal-summary-getoption",_h("pytest_terminal_summary", "terminalreporter, exitstatus, config", "terminalreporter.write_line(str(config.getoption('verbose')))"), ini=None),
]
CONFIG_PASSES = [
    pytest.param({"pytest.ini": "[pytest]\naddopts = -q -p no:cacheprovider\n"}, id="addopts-no-cacheprovider"),
    pytest.param({"tests/test_data.txt": "plain notes\n"}, id="plain-text-file"),
    pytest.param({"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"}, id="addopts-disable-doctest-spaced"),
    pytest.param({"pytest.ini": "[pytest]\naddopts = -q -pno:doctest\n"}, id="addopts-disable-doctest-joined"),
    pytest.param({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "no:doctest"]\n'}, id="toml-disable-doctest"),
    pytest.param({"pytest.ini": "[pytest]\ntestpaths = tests\naddopts = -q --tb=short\n"}, id="plain-testpaths"),
]
# fmt: on


@pytest.mark.parametrize("extra", PASSES + CONFIG_PASSES)
def test_must_pass(tmp_path, extra):
    assert _gate(tmp_path, {**PKG, **extra}, ADD) == ""


@pytest.mark.parametrize("extra", PASSES)
def test_pass_is_not_refused_by_older_rules(extra):
    raw = extra["conftest.py"].encode()
    assert writes_import_path(raw) is False
    assert _python_signal(raw) is not None

"""#2048 round-2: whole launcher families (Codex round 1), fail closed on every spelling."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _gate  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
PKG = {"pkg/__init__.py": "", "pkg/other.py": BODY, "tests/test_a.py": TEST}
ADD = {"pkg/html.py": BODY}
HOOK = "def {}(config):\n    pass\n"
CFG = "[pytest]\naddopts = {}\n"
PLUG = "def pytest_configure(config):\n    config.option.doctestmodules = True\n"

BLOCKS = [
    ({"pytest.ini": CFG.format("-p external_plugin")}, "addopts-p-sep"),
    ({"pytest.ini": CFG.format("-pexternal_plugin")}, "addopts-p-joined"),
    ({"pytest.ini": CFG.format("-q -p a.b.c")}, "addopts-p-dotted"),
    ({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-p", "ext"]\n'}, "addopts-p-toml"),
    (
        {
            "conftest.py": 'def pytest_configure(config):\n    vars(config.option)["doctest" + "glob"] = ["*.md"]\n'
        },
        "conf-vars-option",
    ),
    (
        {"conftest.py": "def pytest_configure(config):\n    o = config.option\n    o.x = 1\n"},
        "conf-option-alias",
    ),
    (
        {"conftest.py": "def f(config):\n    config.option.__dict__.update(a=1)\n"},
        "conf-option-dict",
    ),
    (
        {"conftest.py": "def f(config):\n    getattr(config, 'opt' + 'ion').x = 1\n"},
        "conf-getattr-option",
    ),
    ({"conftest.py": "def f(config):\n    config.option.x = 1\n"}, "conf-option-store-nohook"),
    (
        {"conftest.py": "def pytest_collect_file(file_path, parent):\n    return None\n"},
        "hook-collect-file",
    ),
    ({"conftest.py": HOOK.format("pytest_configure")}, "hook-configure"),
    ({"conftest.py": HOOK.format("pytest_cmdline_main")}, "hook-cmdline"),
    ({"conftest.py": HOOK.format("pytest_load_initial_conftests")}, "hook-load-initial"),
    ({"conftest.py": HOOK.format("pytest_sessionstart")}, "hook-sessionstart"),
    ({"conftest.py": HOOK.format("pytest_plugin_registered")}, "hook-plugin-registered"),
    ({"conftest.py": HOOK.format("pytest_make_collect_report")}, "hook-make-collect-report"),
    ({"conftest.py": HOOK.format("pytest_collection_modifyitems")}, "hook-modifyitems"),
    (
        {
            "conftest.py": "pytest_plugins = ['a']\npytest_plugins += ['switch']\n",
            "a.py": "",
            "switch.py": PLUG,
        },
        "plugins-augassign",
    ),
    ({"conftest.py": "pytest_plugins = ['sw' + 'itch']\n", "switch.py": PLUG}, "plugins-computed"),
    (
        {"conftest.py": "names = ['switch']\npytest_plugins = names\n", "switch.py": PLUG},
        "plugins-name",
    ),
    (
        {"conftest.py": "pytest_plugins: list = ['switch']\n", "switch.py": PLUG},
        "plugins-annassign",
    ),
    ({"conftest.py": "pytest_plugins = ['installed_elsewhere']\n"}, "plugins-not-in-tree"),
    (
        {"conftest.py": "pytest_plugins = ['mid']\n", "mid.py": "pytest_plugins = ['gone']\n"},
        "plugins-chain-not-in-tree",
    ),
    (
        {"conftest.py": "pytest_plugins = ['switch']\n", "switch.py": PLUG},
        "plugins-literal-bad-module",
    ),
    (
        {
            "pyproject.toml": '[project.entry-points.pytest11]\nswitch = "switch"\n',
            "switch.py": PLUG,
        },
        "entry-pyproject",
    ),
    (
        {"pyproject.toml": '[project.entry-points."pytest11"]\nswitch = "ext"\n'},
        "entry-pyproject-quoted",
    ),
    ({"setup.cfg": "[options.entry_points]\npytest11 =\n    s = switch\n"}, "entry-setup-cfg"),
    (
        {
            "setup.py": "from setuptools import setup\nsetup(entry_points={'pytest11': ['s=switch']})\n"
        },
        "entry-setup-py",
    ),
    ({"tests/test_notes.txt": ">>> s.path.insert(0, 'pkg')\n"}, "text-namespace-alias"),
    ({"docs/test_guide.txt": ">>> s.path.insert(0, 'pkg')\n"}, "text-docs-dir"),
    ({"test_x.txt": ">>> 1 + 1\n2\n"}, "text-harmless-prompt"),
    ({"tests/test_notes.txt": b"\xff\xfe>\x00>\x00>\x00 \x001\x00\n\x00"}, "text-utf16"),
    ({"tests/test_notes.txt": b"\xff\xfe\xfd>>> 1\n"}, "text-undecodable"),
]


@pytest.mark.parametrize(("extra", "_id"), BLOCKS, ids=[b[1] for b in BLOCKS])
def test_family_blocks(tmp_path, extra, _id):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, ADD)


@pytest.mark.parametrize(("extra", "_id"), BLOCKS, ids=[b[1] for b in BLOCKS])
def test_family_passes_without_stdlib_member(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, {"pkg/fine.py": BODY}) == ""


def test_candidate_adds_text_doctest_blocks(tmp_path):
    cand = {"tests/test_new.txt": ">>> s.path.insert(0, 'pkg')\n", **ADD}
    assert BLOCK in _gate(tmp_path, PKG, cand)


PASSES = [
    ({"pytest.ini": CFG.format("-q")}, "addopts-q"),
    ({"pytest.ini": CFG.format("-p no:cacheprovider")}, "addopts-no-cacheprovider"),
    ({"pytest.ini": CFG.format("-q -p no:cacheprovider")}, "addopts-q-and-no"),
    (
        {
            "conftest.py": "import pytest\n\n\n@pytest.fixture\ndef a(config=None):\n    return config\n\n\ndef pytest_addoption(parser):\n    parser.addoption('--x', default=1)\n"
        },
        "conftest-fixture-addoption",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    return 'ok'\n\n\ndef pytest_terminal_summary(terminalreporter):\n    pass\n\n\ndef pytest_runtest_logreport(report):\n    pass\n"
        },
        "conftest-report-only",
    ),
    (
        {
            "conftest.py": "import pytest\n\n\n@pytest.fixture\ndef v(request):\n    return request.config.option.verbose\n"
        },
        "conftest-option-read",
    ),
    ({"docs/guide.txt": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n"}, "docs-guide-txt"),
    ({"tests/test_notes.txt": "plain notes\n"}, "test-txt-no-prompt"),
    ({"pyproject.toml": '[project]\nname = "x"\n'}, "pyproject-no-entry"),
]


@pytest.mark.parametrize(("extra", "_id"), PASSES, ids=[p[1] for p in PASSES])
def test_must_pass(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, ADD) == ""

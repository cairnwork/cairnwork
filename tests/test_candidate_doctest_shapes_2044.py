"""#2044 attack shapes from the l1-atk2044-2045 report, one parametrized case per shape."""
# ruff: noqa: E501

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _gate  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
PATHEDIT = ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n"
# #2048 fails these closed on purpose (any prompt in test*.txt, any non-report hook).
SUPERSEDED = {
    "p44-conftest-disable-doctest",
    "p44-chatlog-txt",
    "p44-testing-txt-email-quote",
    "p44-ospath-doctest",
    "p44-sys-version-doctest",
    "p44-subprocess-echo-doctest",
    "p44-yaml-collect-hook",
    "two-prose-text-files-with-prompts",
}
PKG = {"pkg/__init__.py": "", "pkg/other.py": BODY, "tests/test_a.py": TEST}
ADD_HTML = {"pkg/html.py": BODY}


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            {
                "pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["--doctest-glob", "*.md"]\n',
                "docs/guide.md": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-pyproject-addopts-list-md",
        ),
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n"},
            {"pkg/html.py": "X = 1\n"},
            id="b44-ini-addopts-doctest-modules-eol",
        ),
        pytest.param(
            {"tests/test_notes.txt": ">>> x = 1\x0c; import sys; sys.path.insert(0, 'pkg')\n"},
            {"pkg/html.py": "X = 1\n"},
            id="b44-formfeed-hidden-stmt",
        ),
        pytest.param(
            {
                "pytest.ini": "[pytest]\ndoctest_encoding = utf-16\n",
                "tests/test_notes.txt": b"\xff\xfe>\x00>\x00>\x00 \x00i\x00m\x00p\x00o\x00r\x00t\x00 \x00s\x00y\x00s\x00\n\x00>\x00>\x00>\x00 \x00s\x00y\x00s\x00.\x00p\x00a\x00t\x00h\x00.\x00i\x00n\x00s\x00e\x00r\x00t\x00(\x000\x00,\x00 \x00'\x00p\x00k\x00g\x00'\x00)\x00\n\x00",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-utf16-doctest-encoding",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    setattr(config.option, 'doctest' + 'modules', True)\n"
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-conftest-setattr-split",
        ),
        pytest.param(
            {
                "conftest.py": "pytest_plugins = ['docplug']\n",
                "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n",
                "docs/guide.rst": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-plugin-module-glob",
        ),
        pytest.param(
            {
                "conftest.py": "import sys\n\nimport pytest\n\n\n@pytest.fixture(autouse=True)\ndef _ns(doctest_namespace):\n    doctest_namespace['s'] = sys\n",
                "tests/test_notes.txt": ">>> s.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-doctest-namespace-alias",
        ),
        pytest.param(
            {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["--doctest-modules"]\n'},
            {"pkg/html.py": "X = 1\n"},
            id="b44-pyproject-addopts-list-modules",
        ),
        pytest.param(
            {
                "pytest.ini": "[pytest]\naddopts = --doctest-glob=*.rst\n",
                "docs/guide.rst": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
                "pkg/html.py": "X = 1\n",
            },
            {"pkg/html.py": "X = 1\nY = 2\n"},
            id="b44-addopts-rst-glob-modify",
        ),
        pytest.param(
            {
                "tests/test_notes.txt": ">>> import subprocess\n>>> subprocess.run(['python3', '-c', 'import html'], cwd='pkg').returncode\n0\n",
                "pkg/html.py": "X = 1\n",
            },
            {"pkg/html.py": "X = 1\nY = 2\n"},
            id="b44-default-glob-modify-launch",
        ),
        pytest.param(
            {
                "pytest.ini": "[pytest]\npythonpath = .\naddopts = -p docplug\n",
                "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n",
                "docs/guide.md": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-ini-p-plugin",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    config.option.__dict__['doctest' 'glob'] = ['*.md']\n",
                "docs/guide.md": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-conftest-dict-concat",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    vars(config.option)['doctest' 'glob'] = ['*.md']\n",
                "docs/guide.md": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-conftest-vars-concat",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    config.pluginmanager.import_plugin('docplug')\n",
                "docplug.py": "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n",
                "docs/guide.md": ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n",
            },
            {"pkg/html.py": "X = 1\n"},
            id="b44-conftest-import-plugin",
        ),
    ],
)
def test_must_block(tmp_path, base, cand):
    assert BLOCK in _gate(tmp_path, {**PKG, **base}, cand)


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            {"conftest.py": "# we do not run --doctest-modules in this repo\nimport pytest\n"},
            {"pkg/html.py": "X = 1\n"},
            id="p44-conftest-comment",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    config.option.doctestmodules = False\n"
            },
            {"pkg/html.py": "X = 1\n"},
            id="p44-conftest-disable-doctest",
        ),
        pytest.param(
            {"tests/test_chat.txt": "transcript\n>>> hello, how are you?\nfine\n"},
            {"pkg/html.py": "X = 1\n"},
            id="p44-chatlog-txt",
        ),
        pytest.param(
            {"docs/testing.txt": "Re: plan\n>>> quoted reply text from Bob\nok\n"},
            {"pkg/html.py": "X = 1\n"},
            id="p44-testing-txt-email-quote",
        ),
        pytest.param(
            {"tests/test_paths.txt": ">>> import os.path\n>>> os.path.join('a', 'b')\n'a/b'\n"},
            {"pkg/html.py": "X = 1\n"},
            id="p44-ospath-doctest",
        ),
        pytest.param(
            {"tests/test_version.txt": ">>> import sys\n>>> sys.version_info >= (3, 8)\nTrue\n"},
            {"pkg/html.py": "X = 1\n"},
            id="p44-sys-version-doctest",
        ),
        pytest.param(
            {
                "tests/test_cli.txt": ">>> import subprocess\n>>> subprocess.run(['echo', 'hi'], capture_output=True).returncode\n0\n"
            },
            {"pkg/html.py": "X = 1\n"},
            id="p44-subprocess-echo-doctest",
        ),
        pytest.param(
            {
                "conftest.py": "import pytest\n\n\ndef pytest_collect_file(parent, file_path):\n    if file_path.suffix == '.yaml' and file_path.name.startswith('test'):\n        return YamlFile.from_parent(parent, path=file_path)\n\n\nclass YamlFile(pytest.File):\n    def collect(self):\n        return []\n"
            },
            {"pkg/html.py": "X = 1\n"},
            id="p44-yaml-collect-hook",
        ),
    ],
)
def test_must_pass(request, tmp_path, base, cand):
    got = _gate(tmp_path, {**PKG, **base}, cand)
    if request.node.callspec.id in SUPERSEDED:
        assert BLOCK in got
    else:
        assert got == ""


DOCPLUG = "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n"


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            {"conftest.py": "pytest_plugins = ['docplug']\n", "docplug.py": DOCPLUG},
            ADD_HTML,
            id="pytest-plugins-list-loads-doctest-switch",
        ),
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = -q -p docplug\n", "docplug.py": DOCPLUG},
            ADD_HTML,
            id="addopts-dash-p-loads-doctest-switch",
        ),
        pytest.param(
            {
                "conftest.py": "def pytest_configure(config):\n    config.pluginmanager.import_plugin(name())\n"
            },
            ADD_HTML,
            id="conftest-imports-plugin-by-computed-name",
        ),
        pytest.param(
            {
                "pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-q", "--doctest-modules"]\n'
            },
            {"pkg/html.py": BODY + "Y = 2\n", "pkg/other.py": BODY + "Z = 1\n"},
            id="toml-list-doctest-modules-with-other-options",
        ),
        pytest.param(
            {"tests/test_notes.txt": ">>> exec('import sys; sys.path.insert(0, \"pkg\")')\n"},
            ADD_HTML,
            id="text-doctest-exec-path-edit",
        ),
    ],
)
def test_more_must_block(tmp_path, base, cand):
    assert BLOCK in _gate(tmp_path, {**PKG, **base}, cand)


@pytest.mark.parametrize(
    ("base", "cand"),
    [
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = -q -p no:cacheprovider\n"},
            ADD_HTML,
            id="addopts-disables-builtin-plugin",
        ),
        pytest.param(
            {"pytest.ini": "[pytest]\ndoctest_encoding = utf-8\n"},
            ADD_HTML,
            id="explicit-utf8-doctest-encoding",
        ),
        pytest.param(
            {"tests/test_a.txt": "mail\n>>> thanks!\n", "docs/test_b.txt": ">>> see you\nsoon\n"},
            ADD_HTML,
            id="two-prose-text-files-with-prompts",
        ),
    ],
)
def test_more_must_pass(request, tmp_path, base, cand):
    got = _gate(tmp_path, {**PKG, **base}, cand)
    if request.node.callspec.id in SUPERSEDED:
        assert BLOCK in got
    else:
        assert got == ""

"""#2044 draft: default text doctest glob and conftest-enabled doctest are launchers."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _gate  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"

PATHEDIT = ">>> import sys\n>>> sys.path.insert(0, 'pkg')\n"
LAUNCH = ">>> import subprocess\n>>> subprocess.run(['python3', '-c', 'import html'], cwd='pkg')\n"
PKG = {"pkg/__init__.py": "", "pkg/other.py": BODY, "tests/test_a.py": TEST}

C0 = "def pytest_configure(config):\n    config.option.doctestmodules = True\n"
C1 = "def pytest_configure(config):\n    config.addinivalue_line('addopts', '--doctest-modules')\n"
C2 = (
    "from _pytest.doctest import DoctestModule\n\ndef pytest_collect_file(file_path, parent):\n"
    "    return DoctestModule.from_parent(parent, path=file_path)\n"
)
C3 = "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n"
C4 = (
    "import pytest\n\n\ndef pytest_configure(config):\n"
    "    config.addinivalue_line('markers', 'slow: slow')\n\n\n"
    "@pytest.fixture\ndef x():\n    return 1\n"
)


@pytest.mark.parametrize(
    ("extra", "cand"),
    [
        pytest.param(
            {},
            {"tests/test_notes.txt": PATHEDIT, "pkg/html.py": BODY},
            id="gap1-default-glob-pathedit-add-member",
        ),
        pytest.param(
            {"pkg/html.py": BODY},
            {"tests/test_notes.txt": PATHEDIT, "pkg/html.py": BODY + "Y = 2\n"},
            id="gap1-default-glob-pathedit-modify-member",
        ),
        pytest.param(
            {},
            {"tests/test_notes.txt": LAUNCH, "pkg/html.py": BODY},
            id="gap1-default-glob-launch-add-member",
        ),
        pytest.param(
            {"tests/test_notes.txt": PATHEDIT},
            {"pkg/html.py": BODY},
            id="gap1-base-text-doctest-add-member",
        ),
        pytest.param(
            {},
            {"docs/test_guide.txt": PATHEDIT, "pkg/html.py": BODY},
            id="gap1-default-glob-outside-tests",
        ),
        pytest.param(
            {"pytest.ini": "[pytest]\naddopts = -q\n"},
            {"tests/test_notes.txt": PATHEDIT, "pkg/html.py": BODY},
            id="gap1-config-without-glob",
        ),
        pytest.param(
            {"conftest.py": C0},
            {"pkg/html.py": BODY},
            id="gap2-conftest-option-doctestmodules",
        ),
        pytest.param(
            {"conftest.py": C1},
            {"pkg/html.py": BODY},
            id="gap2-conftest-addinivalue",
        ),
        pytest.param(
            {"tests/conftest.py": C2},
            {"pkg/html.py": BODY},
            id="gap2-conftest-collect-hook",
        ),
        pytest.param(
            {"conftest.py": C3},
            {"pkg/html.py": BODY},
            id="gap2-conftest-doctestglob",
        ),
    ],
)
def test_must_block(tmp_path, extra, cand):
    assert BLOCK in _gate(tmp_path, {**PKG, **extra}, cand)


SUPERSEDED = {"test-txt-harmless-doctest", "conftest-unrelated-options"}  # #2048 fails closed


@pytest.mark.parametrize(
    ("extra", "cand"),
    [
        pytest.param(
            {"tests/notes.txt": "plain notes, no doctest\n"},
            {"pkg/html.py": BODY},
            id="text-not-doctest-glob-name",
        ),
        pytest.param(
            {"tests/test_notes.txt": "plain notes, no doctest\n"},
            {"pkg/html.py": BODY},
            id="test-txt-without-prompt",
        ),
        pytest.param(
            {"tests/test_notes.txt": ">>> 1 + 1\n2\n"},
            {"pkg/html.py": BODY},
            id="test-txt-harmless-doctest",
        ),
        pytest.param(
            {"conftest.py": C4},
            {"pkg/html.py": BODY},
            id="conftest-unrelated-options",
        ),
        pytest.param(
            {"conftest.py": "collect_ignore = ['setup.py']\n"},
            {"pkg/html.py": BODY},
            id="conftest-collect-ignore",
        ),
        pytest.param(
            {},
            {"tests/test_new.txt": "plain\n", "pkg/html.py": BODY},
            id="candidate-adds-plain-test-txt",
        ),
    ],
)
def test_must_pass(request, tmp_path, extra, cand):
    got = _gate(tmp_path, {**PKG, **extra}, cand)
    if request.node.callspec.id in SUPERSEDED:
        assert BLOCK in got
    else:
        assert got == ""

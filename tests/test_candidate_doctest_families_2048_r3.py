"""#2048 round 3: hooks from other modules, symlinks, option method binding, egg-info."""
# ruff: noqa: E501

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _git, _write  # noqa: E402

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation  # noqa: E402
from cairnwork.workspace import CandidateRejected  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
PKG = {"pkg/__init__.py": "", "pkg/other.py": BODY, "tests/test_a.py": TEST}
ADD = {"pkg/html.py": BODY}
SET = "def go(config):\n    config.option.doctestglob = ['*.md']\n"


def _put(repo: Path, files: dict) -> None:
    plain = {k: v for k, v in files.items() if not isinstance(v, tuple)}
    _write(repo, plain)
    for name, value in files.items():
        if isinstance(value, tuple):  # ("->", target): a git symlink
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            os.symlink(value[1], repo / name)


def _gate(tmp_path: Path, base: dict, cand: dict) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _put(repo, base)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    first = _git(repo, "rev-parse", "HEAD")
    _put(repo, cand)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    try:
        refuse_new_sys_path_mutation(repo, first, _git(repo, "rev-parse", "HEAD"), list(cand))
    except CandidateRejected as exc:
        return str(exc)
    return ""


RPT = "def pytest_report_header(config):\n    return {}\n"
BLOCKS = [
    (
        {"conftest.py": "from helper import pytest_configure\n", "helper.py": SET},
        "from-import-hook",
    ),
    (
        {"conftest.py": "from helper import pytest_report_header\n", "helper.py": SET},
        "from-import-safe-name",
    ),
    ({"conftest.py": "from helper import *\n", "helper.py": SET}, "star-import"),
    ({"conftest.py": "from . import *\n"}, "star-import-relative"),
    (
        {"conftest.py": "import helper as h\npytest_configure = h.go\n", "helper.py": SET},
        "assign-hook",
    ),
    ({"conftest.py": "import helper as pytest_configure\n", "helper.py": SET}, "import-alias-hook"),
    (
        {"conftest.py": "from helper import go as pytest_collect_file\n", "helper.py": SET},
        "from-alias-hook",
    ),
    ({"conftest.py": "import helper\npytest_sessionstart: object = helper.go\n"}, "annassign-hook"),
    ({"conftest.py": "for pytest_configure in []:\n    pass\n"}, "for-target-hook"),
    (
        {"conftest.py": ("->", "helper.py"), "helper.py": "def pytest_configure(c):\n    pass\n"},
        "symlink-conftest",
    ),
    (
        {"tests/conftest.py": ("->", "../helper.py"), "helper.py": "X = 1\n"},
        "symlink-conftest-nested",
    ),
    (
        {"tests/test_notes.txt": ("->", "../docs/g.txt"), "docs/g.txt": ">>> 1\n"},
        "symlink-test-txt",
    ),
    (
        {"tests/test_notes.txt": ("->", "../docs/g.rst"), "docs/g.rst": "plain\n"},
        "symlink-test-txt-plain-target",
    ),
    ({"pytest.ini": ("->", "real.ini"), "real.ini": "[pytest]\naddopts = -q\n"}, "symlink-config"),
    (
        {"pyproject.toml": ("->", "real.toml"), "real.toml": "[project]\nname='x'\n"},
        "symlink-pyproject",
    ),
    (
        {
            "conftest.py": "pytest_plugins = ['plug']\n",
            "plug.py": ("->", "real.py"),
            "real.py": "X = 1\n",
        },
        "symlink-plugin",
    ),
    (
        {
            "conftest.py": "pytest_plugins = ['a.plug']\n",
            "a/__init__.py": "",
            "a/plug.py": ("->", "../real.py"),
            "real.py": "X = 1\n",
        },
        "symlink-plugin-dotted",
    ),
    (
        {
            "conftest.py": RPT.format("1")
            + "\ndef pytest_report_header(config):\n    s = config.option.__setattr__\n    s('doctest' + 'glob', ['*.md'])\n"
        },
        "option-bound-method",
    ),
    (
        {"conftest.py": "def pytest_report_header(config):\n    o = config.option\n    return 1\n"},
        "option-alias",
    ),
    (
        {"conftest.py": "def pytest_report_header(config):\n    return config.option\n"},
        "option-bare-value",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    return config.option._get_kwargs\n"
        },
        "option-underscore-attr",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    f = config.option.verbose\n    return f\n"
        },
        "option-attr-stored",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    return config.option.verbose.__class__\n"
        },
        "option-attr-chained",
    ),
    (
        {"conftest.py": "def pytest_report_header(config):\n    return config.option.verbose()\n"},
        "option-attr-called",
    ),
    ({"foo.egg-info/entry_points.txt": "[pytest11]\nfoo = foo.plug\n"}, "egg-info-pytest11"),
    (
        {"src/foo-1.0.dist-info/entry_points.txt": "[pytest11]\nfoo = foo.plug\n"},
        "dist-info-pytest11",
    ),
    (
        {"src/foo.egg-info/entry_points.txt": "[console_scripts]\nx = y:z\n\n[PYTEST11]\na = b\n"},
        "egg-info-upper",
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
            "conftest.py": "def pytest_report_header(config):\n    return str(config.option.verbose)\n"
        },
        "report-hook-reads-option",
    ),
    (
        {
            "conftest.py": "def pytest_report_header(config):\n    return config.option.verbose > 1\n"
        },
        "report-hook-compares",
    ),
    ({"conftest.py": "import helper\n", "helper.py": SET}, "plain-import-helper"),
    ({"conftest.py": "from helper import go\n", "helper.py": SET}, "from-import-non-hook-name"),
    (
        {"conftest.py": "import pytest\n\n\n@pytest.fixture\ndef f():\n    return 1\n"},
        "fixture-imports",
    ),
    ({"tests/conftest.py": "X = 1\n", "docs/real.txt": "plain\n"}, "regular-conftest"),
    ({"tests/test_notes.txt": "plain\n", "docs/g.txt": "plain\n"}, "regular-test-txt"),
    ({"pytest.ini": "[pytest]\naddopts = -q\n"}, "regular-config"),
    ({"docs/link.md": ("->", "g.txt"), "docs/g.txt": "plain\n"}, "symlink-unrelated"),
    ({"foo.egg-info/entry_points.txt": "[console_scripts]\nx = y:z\n"}, "egg-info-no-pytest11"),
    ({"foo.egg-info/PKG-INFO": "pytest11\n"}, "egg-info-other-file"),
]


@pytest.mark.parametrize(("extra", "_id"), PASSES, ids=[p[1] for p in PASSES])
def test_must_pass(tmp_path, extra, _id):
    assert _gate(tmp_path, {**PKG, **extra}, ADD) == ""

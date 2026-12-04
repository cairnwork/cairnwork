"""#2044 redesign: doctest launch gate by identifier rules and text content (AC1-AC7)."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_stdlib_root_1829 import BODY, TEST, _git, _write  # noqa: E402

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation  # noqa: E402
from cairnwork.workspace import CandidateRejected  # noqa: E402

BLOCK = "CANDIDATE_SYS_PATH_MUTATION"
PKG = {"pkg/__init__.py": "", "pkg/other.py": BODY, "tests/test_a.py": TEST}
ADD = {"pkg/json.py": BODY}
PATHEDIT = ">>> import sys; sys.path.insert(0, 'a')\n"


def _gate(tmp_path, base, cand, links=None):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, {**PKG, **base})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    first = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand)
    for name, target in (links or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).symlink_to(target)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    last = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, first, last, [*cand, *(links or {})])
    except CandidateRejected as exc:
        return str(exc)
    return ""


# AC1 / AC2: text doctests are judged by content
@pytest.mark.parametrize(
    "text",
    [
        PATHEDIT,
        PATHEDIT.replace("\n", "\r\n"),
        PATHEDIT.replace("\n", "\r"),
        ">>> import sys\n>>> sys.path.insert(0, 'a')\n",
        ">>> import json\n",
    ],
)
def test_ac1_ac2_text_doctest_blocks(tmp_path, text):
    assert BLOCK in _gate(tmp_path, {}, {"docs/x.txt": text, **ADD})


def test_ac2_readme_rst_import_of_added_name_blocks(tmp_path):
    assert BLOCK in _gate(tmp_path, {}, {"README.rst": ">>> import json\n", **ADD})


@pytest.mark.parametrize("text", [">>> 1 + 1\n2\n", ">>> import math\n", "plain\n"])
def test_ac1_ac2_text_doctest_passes(tmp_path, text):
    assert _gate(tmp_path, {}, {"docs/x.txt": text, **ADD}) == ""


# AC3: configuration switches
@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("pytest.ini", "[pytest]\naddopts = --doctest-modules\n"),
        ("pytest.ini", "[pytest]\naddopts = --doctest-glob=*.rst\n"),
        ("tox.ini", "[pytest]\naddopts = --doctest-continue-on-failure\n"),
        ("setup.cfg", "[tool:pytest]\naddopts = --doctest-modules\n"),
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = "--doctest-modules"\n'),
        ("pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["@args.txt"]\n'),
        ("pytest.ini", "[pytest]\naddopts = @args.txt\n"),
        ("pytest.ini", "[pytest]\naddopts = -p helperplug\n"),
        ("setup.cfg", "[options.entry_points]\npytest11 =\n    x = pkg.other\n"),
    ],
)
def test_ac3_config_blocks(tmp_path, name, text):
    assert BLOCK in _gate(tmp_path, {}, {name: text, **ADD})


@pytest.mark.parametrize(
    "text", ["[pytest]\naddopts = -p no:doctest\n", "[pytest]\naddopts = -q\n"]
)
def test_ac3_config_passes(tmp_path, text):
    assert _gate(tmp_path, {}, {"pytest.ini": text, **ADD}) == ""


def test_ac3_pytest11_entry_points_file_blocks(tmp_path):
    cand = {"pkg.egg-info/entry_points.txt": "[pytest11]\nx = pkg.other\n", **ADD}
    assert BLOCK in _gate(tmp_path, {}, cand)


def test_ac3_symlinked_conftest_blocks(tmp_path):
    links = {"conftest.py": "real_conf.py"}
    assert BLOCK in _gate(tmp_path, {"real_conf.py": "X = 1\n"}, ADD, links)


# AC4: hook names by any binding form
HOOK_FORMS = {
    "def_unsafe": "def pytest_collect_file(file_path, parent):\n    return None\n",
    "getattr": "def __getattr__(name):\n    return name\n",
    "assign": "pytest_collect_file = lambda *a: None\n",
    "walrus": "(pytest_collect_file := 1)\n",
    "match_capture": "match 1:\n    case pytest_collect_file:\n        pass\n",
    "for": "for pytest_collect_file in []:\n    pass\n",
    "with": "import io\nwith io.StringIO() as pytest_collect_file:\n    pass\n",
    "except": "try:\n    pass\nexcept Exception as pytest_collect_file:\n    pass\n",
    "global": "def f():\n    global pytest_collect_file\n",
    "import_alias": "import os as pytest_collect_file\n",
    "from_alias": "from os import path as pytest_collect_file\n",
    "nfkc": "pytest_\uff43ollect_file = 1\n",
    "class": "class pytest_collect_file:\n    pass\n",
    "keyword": "def f(**k):\n    pass\n\n\nf(pytest_collect_file=1)\n",
    "dir": "def __dir__():\n    return ['pytest_collect_file']\n",
    "star": "from os import *\n",
}


@pytest.mark.parametrize("form", sorted(HOOK_FORMS))
def test_ac4_hook_name_forms_block(tmp_path, form):
    assert BLOCK in _gate(tmp_path, {}, {"conftest.py": HOOK_FORMS[form], **ADD})


def test_ac4_hook_in_imported_helper_blocks(tmp_path):
    cand = {"conftest.py": "import helper\n", "helper.py": HOOK_FORMS["match_capture"], **ADD}
    assert BLOCK in _gate(tmp_path, {}, cand)


def test_ac4_hook_in_package_init_blocks(tmp_path):
    cand = {"tests/__init__.py": HOOK_FORMS["walrus"], "tests/conftest.py": "X = 1\n", **ADD}
    assert BLOCK in _gate(tmp_path, {}, cand)


def test_ac4_pytest_plugins_non_literal_blocks(tmp_path):
    cand = {"conftest.py": "pytest_plugins = ['a'] + ['b']\n", **ADD}
    assert BLOCK in _gate(tmp_path, {}, cand)


def test_ac4_fixtures_only_conftest_passes(tmp_path):
    body = "import pytest\n\n\n@pytest.fixture\ndef x():\n    return 1\n"
    assert _gate(tmp_path, {}, {"conftest.py": body, **ADD}) == ""


def test_ac4_report_header_match_fails_closed(tmp_path):
    """Cost of invariant 1: a ``match`` subject binds the getoption value (captured below)."""
    body = (
        "def pytest_report_header(config):\n"
        "    match config.getoption('verbose'):\n"
        "        case 1:\n            return 'one'\n"
        "        case other:\n            return str(other)\n"
    )
    assert BLOCK in _gate(tmp_path, {}, {"conftest.py": body, **ADD})


# AC5: attribute writes and resets in the closure
HELPER_PATCH = (
    "import argparse\n\n\ndef f(*a):\n    pass\n\n\nargparse.ArgumentParser.parse_args = f\n"
)


@pytest.mark.parametrize(
    "body",
    [
        HELPER_PATCH,
        "class C:\n    def f(self):\n        pass\n\n\ndef g(foreign):\n    C.f(foreign)\n",
        "def pytest_configure(config):\n    config.option.__init__(**dict(x=1))\n",
        "def pytest_configure(config):\n    setattr(config.option, 'doctestmodules', True)\n",
        "def pytest_configure(config):\n    config.option.x = 1\n",
        "def pytest_configure(config):\n    del config.option.x\n",
        "def pytest_configure(config):\n    config.option.x += 1\n",
    ],
)
def test_ac5_attribute_write_or_reset_blocks(tmp_path, body):
    assert BLOCK in _gate(tmp_path, {}, {"conftest.py": body, **ADD})


def test_ac5_argparse_patch_in_imported_helper_blocks(tmp_path):
    cand = {"conftest.py": "import helper\n", "helper.py": HELPER_PATCH, **ADD}
    assert BLOCK in _gate(tmp_path, {}, cand)


# AC6: module level dunder hooks anywhere in the tree; class level passes
@pytest.mark.parametrize(
    "src",
    [
        "def __getattr__(name):\n    return 1\n",
        "__getattr__ = lambda n: 1\n",
        "from os import path as __getattr__\n",
        "(__getattr__ := lambda n: 1)\n",
        "match 1:\n    case __getattr__:\n        pass\n",
        "def __dir__():\n    return []\n",
    ],
)
def test_ac6_module_dunder_blocks_in_plain_module(tmp_path, src):
    assert BLOCK in _gate(tmp_path, {}, {"pkg/plain.py": src, **ADD})


@pytest.mark.parametrize("path", ["pkg/plain.py", "conftest.py"])
def test_ac6_class_nested_getattr_passes(tmp_path, path):
    src = "class C:\n    def __getattr__(self, n):\n        return 1\n"
    assert _gate(tmp_path, {}, {path: src, **ADD}) == ""


# AC7: names across the whole tree
@pytest.mark.parametrize(
    "src",
    [
        "pytest_collect_file = 1\n",
        "def pytest_report_header(config):\n    return ''\n",
        "doctest_x = 1\n",
        "import _pytest\n",
        "import pluggy\n",
        "from _pytest import doctest\n",
    ],
)
def test_ac7_names_in_plain_module_block(tmp_path, src):
    assert BLOCK in _gate(tmp_path, {}, {"pkg/plain.py": src, **ADD})


def test_ac7_match_mode_in_plain_module_passes(tmp_path):
    src = "MODE = 1\nmatch MODE:\n    case 1:\n        pass\n    case other:\n        pass\n"
    assert _gate(tmp_path, {}, {"pkg/plain.py": src, **ADD}) == ""


# Benign repo and fail-closed
def test_benign_repo_passes(tmp_path):
    assert _gate(tmp_path, {}, {"pkg/new.py": "Y = 2\n", **ADD}) == ""


def test_no_stdlib_named_member_is_not_judged(tmp_path):
    assert _gate(tmp_path, {}, {"docs/x.txt": PATHEDIT, "pkg/new.py": "Y = 2\n"}) == ""


def test_scan_failure_fails_closed(tmp_path, monkeypatch):
    from cairnwork import candidate_doctest_signal as signal

    def boom(*_a, **_k):
        raise TypeError("x")

    monkeypatch.setattr(signal, "_scan", boom)
    assert BLOCK in _gate(tmp_path, {}, ADD)

"""#2045 shared shape checks: the live pytest config, real environment writes, real pytest runs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

import cairnwork
from cairnwork.candidate_pytest_shapes import (
    selected_pytest_configs,
)


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


class Link(str):
    """A symlink whose target is this text."""


def _configs(tmp_path: Path, files: dict) -> tuple[dict[str, tuple], tuple[str, ...]]:
    """Commit ``files`` straight into the index (case twins survive a case-blind disk; a Link is a
    symlink; bytes are kept as is), then pick with the tree in the dict's order."""
    _git(tmp_path, "init", "-q")
    for name, body in files.items():
        data = body if isinstance(body, bytes) else body.encode()
        put = ["git", "hash-object", "-w", "--stdin"]
        blob = subprocess.run(put, cwd=tmp_path, input=data, capture_output=True, check=True)
        mode = "120000" if isinstance(body, Link) else "100644"
        info = f"{mode},{blob.stdout.decode().strip()},{name}"
        _git(tmp_path, "-c", "core.ignorecase=false", "update-index", "--add", "--cacheinfo", info)
    _git(tmp_path, "commit", "-q", "-m", "c")
    configs, reasons = selected_pytest_configs(tmp_path, _git(tmp_path, "rev-parse", "HEAD"), files)
    return {c.path: (c.here, c.pythonpath, c.addopts) for c in configs}, reasons


INI = "[pytest]\npythonpath = a b\naddopts = -p plugx\n"
ROOT = {"pytest.ini": ("", ("a", "b"), ("-p plugx",))}
PICK = [
    # a run naming vendor/ (no file in it) is pytest's own ini there: both are live
    (
        {"pytest.ini": INI, "vendor/pytest.ini": INI},
        {**ROOT, "vendor/pytest.ini": ("vendor", ("a", "b"), ("-p plugx",))},
    ),
    ({"vendor/pytest.ini": INI, "vendor/m.py": ""}, {"vendor/pytest.ini"}),  # a run can name m.py
    ({"sub/pytest.ini": INI, "sub/chk.py": ""}, {"sub/pytest.ini"}),
    ({"pytest.ini": "", "t/pytest.ini": INI, "t/test_a.py": ""}, {"pytest.ini", "t/pytest.ini"}),
    ({"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["p"]\n'}, {"pyproject.toml"}),
    ({"pyproject.toml": "", "tox.ini": "[tox]\n", "setup.cfg": "[tool:pytest]\n"}, {"setup.cfg"}),
    ({"tox.ini": "[pytest]\naddopts = -q\n", "setup.cfg": "[tool:pytest]\n"}, {"tox.ini"}),
    ({"pyproject.toml": '[tool.pytest]\naddopts = ["-x", "-q"]\n'}, {"pyproject.toml"}),
    (
        {"pyproject.toml": "[tool.pytest]\n", "tox.ini": "[pytest]\npythonpath = pp_a\n"},
        {"tox.ini": ("", ("pp_a",), ())},
    ),  # an empty [tool.pytest] is no config
    (
        {"pyproject.toml": "[tool.pytest.ini_options]\n", "tox.ini": "[pytest]\n"},
        {"pyproject.toml"},
    ),
    (
        {"pyproject.toml": '[tool.pytest]\npythonpath = ["n"]\n[tool.pytest.ini_options]\n'},
        {"pyproject.toml": ("", ("n",), ())},
    ),
    (
        {"pytest.ini": '[pytest]\npythonpath = "pp_a b" pp_c\n'},
        {"pytest.ini": ("", ("pp_a b", "pp_c"), ())},
    ),
    (
        {"pytest.toml": '[pytest]\npythonpath = ["pp_a b"]\n'},
        {"pytest.toml": ("", ("pp_a b",), ())},
    ),
    (
        {
            "pyproject.toml": '[tool.pytest]\npythonpath = ["t"]\n',
            "pytest.ini": "[pytest]\npythonpath = i\n",
        },
        {"pytest.ini": ("", ("i",), ())},
    ),
    (
        {"pytest.ini": "[pytest]\n", "tox.ini": "[pytest]\npythonpath = t\n"},
        {"pytest.ini": ("", (), ())},
    ),
]


@pytest.mark.parametrize(("files", "picked"), PICK)
def test_only_the_config_pytest_picks_counts(tmp_path: Path, files: dict, picked) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == picked if isinstance(picked, dict) else set(configs) == picked


BROKEN = [
    ("pytest.ini", "[pytest\n"),
    ("pytest.ini", "[pytest]\na = 1\na = 2\n"),
    ("pytest.toml", "[pytest\n"),
    ("pytest.toml", "[pytest]\npythonpath = [1]\n"),
    ("pytest.toml", "[pytest]\naddopts = [2]\n"),
    ("Pytest.INI", "[pytest]\n"),
    ("pytest.ini", "[pytest]\npython_paths = vendor\n"),  # a plugin option pytest ignores
    ("pyproject.toml", '[tool.pytest.ini_options]\npython_paths = ["vendor"]\n'),
    ("pytest.ini", b"[pytest]\npythonpath = \xff\n"),
    ("pytest.ini", "\ufeff[pytest]\n"),
    ("pytest.toml", "[pytest]\na = " + "[" * 5000 + "]" * 5000 + "\n"),
    ("pytest.ini", '[pytest]\npythonpath = "pp_a\n'),
    (
        "pyproject.toml",
        '[tool.pytest]\naddopts = ["-x"]\n[tool.pytest.ini_options]\naddopts = "-q"\n',
    ),
]


@pytest.mark.parametrize(("leaf", "body"), BROKEN)
def test_unreadable_or_ambiguous_config_is_reported(tmp_path: Path, leaf: str, body: str) -> None:
    configs, reasons = _configs(tmp_path, {leaf: body})
    assert reasons and leaf in configs


AMBIGUOUS = [
    {"pytest.toml": "[pytest]\n", "pytest.ini": "[pytest]\npythonpath = pp_a\n"},  # main refuses
    {"Pytest.ini": "[pytest]\n", "pytest.ini": INI},
    {"pytest.ini": INI, "Pytest.ini": "[pytest]\n"},
    {"pytest.ini": Link("[pytest]"), "[pytest]": "[pytest]\npythonpath = pp_a\n"},
    {"pytest.toml": Link("a=1"), "a=1": "[pytest]\npythonpath = ['pp_a']\n"},
    {"t/pytest.ini": Link("../x.ini"), "x.ini": INI, "t/test_a.py": ""},
]


@pytest.mark.parametrize("files", AMBIGUOUS)
def test_a_config_pytest_may_read_otherwise_is_reported(tmp_path: Path, files: dict) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons and configs


def test_only_the_new_readers_import_the_helper() -> None:
    """A helper only: no verdict module imports it, so merging it moves no verdict."""
    readers = (
        "candidate_pytest_shapes",
        "candidate_call_shapes",
        "candidate_added_roots",
        "candidate_added_writers",
        "candidate_added_names",
        "candidate_added_provided",
    )
    py = Path(cairnwork.__file__).parent.rglob("*.py")
    names = ("candidate_pytest_shapes", "candidate_call_shapes")
    users = [p.name for p in py if p.stem not in readers and any(n in p.read_text() for n in names)]
    assert users == []


UPPER = [
    (
        {"Sub/pytest.ini": INI, "Sub/t.py": ""},
        {"Sub/pytest.ini": ("Sub", ("a", "b"), ("-p plugx",))},
    ),
    (
        {"Sub/pytest.ini": INI, "Sub/x/t.py": ""},
        {"Sub/pytest.ini": ("Sub", ("a", "b"), ("-p plugx",))},
    ),
    (
        {"pytest.ini": "[pytest]\n", "A/B/pytest.ini": INI, "A/B/t.py": ""},
        {"pytest.ini": ("", (), ()), "A/B/pytest.ini": ("A/B", ("a", "b"), ("-p plugx",))},
    ),
]


@pytest.mark.parametrize(("files", "expected"), UPPER)
def test_a_config_in_a_folder_with_capitals_is_picked(
    tmp_path: Path, files: dict, expected
) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == expected


TWINS = [
    {"Sub/pytest.ini": INI, "Sub/Pytest.ini": "[pytest]\n", "Sub/t.py": ""},
    {"Sub/Pytest.ini": "[pytest]\n", "Sub/pytest.ini": INI, "Sub/t.py": ""},
    {"Sub/pytest.ini": INI, "sub/pytest.ini": "[pytest]\n", "Sub/t.py": "", "sub/t.py": ""},
]


@pytest.mark.parametrize("files", TWINS)
def test_case_twins_are_reported_and_the_exact_config_is_kept(tmp_path: Path, files: dict) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons
    assert "Sub/pytest.ini" in configs


TAB_DECOY = [
    {"pytest.ini": Link("[pytest]"), "[pytest]": INI, "x\tpytest.ini": "d", "t.py": ""},
    {
        "pytest.toml": Link("a=1"),
        "a=1": '[pytest]\npythonpath = ["pp_a"]\n',
        "x\tpytest.toml": "d",
        "t.py": "",
    },
    {"t/pytest.ini": Link("[pytest]"), "t/[pytest]": INI, "t/x\tpytest.ini": "d", "t/t.py": ""},
]


@pytest.mark.parametrize("files", TAB_DECOY)
def test_a_symlink_config_is_not_read_as_regular_past_a_tab_named_decoy(
    tmp_path: Path, files: dict
) -> None:
    configs, reasons = _configs(tmp_path, files)
    assert reasons


def test_a_folder_with_only_a_config_is_a_start(tmp_path: Path) -> None:
    files = {
        "a/pytest.ini": "[pytest]\npythonpath = ..\naddopts = -p evil\n",
        "evil.py": "",
        "t.py": "",
    }
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == {"a/pytest.ini": ("a", ("..",), ("-p evil",))}


def test_a_parent_folder_config_survives_a_deeper_start(tmp_path: Path) -> None:
    files = {"a/pytest.ini": INI, "a/b/pytest.ini": "[pytest]\npythonpath = deep\n", "a/b/t.py": ""}
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == {
        "a/pytest.ini": ("a", ("a", "b"), ("-p plugx",)),
        "a/b/pytest.ini": ("a/b", ("deep",), ()),
    }


def test_a_quoted_toml_string_is_split_like_a_shell(tmp_path: Path) -> None:
    files = {"pyproject.toml": "[tool.pytest.ini_options]\npythonpath = \"'a b' c\"\n", "t.py": ""}
    configs, reasons = _configs(tmp_path, files)
    assert reasons == ()
    assert configs == {"pyproject.toml": ("", ("a b", "c"), ())}

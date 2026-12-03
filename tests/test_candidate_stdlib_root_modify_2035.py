"""#2035: modified stdlib shadows and every supported doctest addopts shape."""

import pytest

from tests.test_candidate_stdlib_root_1829 import BODY, _gate


@pytest.mark.parametrize(
    ("config", "addopts"),
    [
        pytest.param("pytest.ini", "[pytest]\naddopts = --doctest-modules", id="ini-end"),
        pytest.param("setup.cfg", "[tool:pytest]\naddopts = --doctest-modules", id="setup-end"),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = "--doctest-modules"',
            id="pyproject-end",
        ),
        pytest.param(
            "pyproject.toml",
            '[tool.pytest.ini_options]\naddopts = ["--doctest-modules"]',
            id="pyproject-list",
        ),
        pytest.param(
            "pytest.toml", '[pytest]\naddopts = ["--doctest-modules"]', id="pytest-toml-list"
        ),
        pytest.param(
            "pytest.ini", "[pytest]\naddopts = '--doctest-glob=*.txt'", id="ini-quoted-glob"
        ),
        pytest.param("pytest.ini", "[pytest]\naddopts = -q '--doctest-modules'", id="ini-quoted"),
    ],
)
def test_doctest_addopts_shapes_refuse_stdlib_member(tmp_path, config, addopts):
    base = {
        config: addopts + "\n",
        "pkg/__init__.py": "",
        "docs/example.txt": ">>> 1 + 1\n2\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"pkg/html.py": BODY})


@pytest.mark.parametrize(
    ("config", "addopts"),
    [
        pytest.param("pytest.ini", "[pytest]\naddopts = -q", id="ini-no-flag"),
        pytest.param("setup.cfg", "[tool:pytest]\naddopts = -q", id="setup-no-flag"),
        pytest.param(
            "pyproject.toml", '[tool.pytest.ini_options]\naddopts = ["-q"]', id="toml-list-no-flag"
        ),
        pytest.param(
            "pytest.ini", "[pytest]\naddopts = --doctest-modules-xyz", id="flag-prefix-only"
        ),
    ],
)
def test_unrelated_addopts_keep_stdlib_member_allowed(tmp_path, config, addopts):
    base = {config: addopts + "\n", "pkg/__init__.py": ""}
    assert _gate(tmp_path, base, {"pkg/html.py": BODY}) == ""


def test_modified_stdlib_member_used_as_bare_import_stays_allowed(tmp_path):
    base = {
        "pkg/__init__.py": "",
        "pkg/json.py": "VALUE = 1\n",
        "tests/test_probe.py": "import json\n",
    }
    assert _gate(tmp_path, base, {"pkg/json.py": "VALUE = 2\n"}) == ""


def test_unrelated_modified_stdlib_member_stays_allowed(tmp_path):
    base = {"pkg/__init__.py": "", "pkg/json.py": "VALUE = 1\n"}
    assert _gate(tmp_path, base, {"pkg/json.py": "VALUE = 2\n"}) == ""


_LAUNCHERS = {
    "ini-string": {"pytest.ini": "[pytest]\naddopts = -q --doctest-modules\n"},
    "toml-list": {"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["--doctest-modules"]\n'},
    "doctest-glob-key": {"pytest.ini": "[pytest]\ndoctest_glob = *.rst\n"},
}


@pytest.mark.parametrize("launcher", sorted(_LAUNCHERS))
@pytest.mark.parametrize(
    "member",
    [
        pytest.param("pkg/json.py", id="module"),
        pytest.param("pkg/json/__init__.py", id="package-marker"),
        pytest.param("pkg/sub/json.py", id="nested"),
    ],
)
def test_modified_stdlib_member_under_launcher_is_refused(tmp_path, launcher, member):
    base = {
        **_LAUNCHERS[launcher],
        "pkg/__init__.py": "",
        "pkg/sub/__init__.py": "",
        member: "VALUE = 1\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {member: "VALUE = 2\n"})


def test_modified_stdlib_member_with_launcher_added_in_same_candidate_is_refused(tmp_path):
    base = {"pkg/__init__.py": "", "pkg/json.py": "VALUE = 1\n"}
    change = {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n", "pkg/json.py": "VALUE = 2\n"}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, change)

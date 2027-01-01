"""Fixed bugs whose only property test so far did not tell the parent from the fix: an input the
old code crashed on, missed or misjudged is refused (or followed), with the code or message that
says why (f4a1d459f8 #626, 5f65b4ac06 #1022, cebabc3fbd #1010, ad37f6084b #928, 6896215eca #701).
"""

from __future__ import annotations

import ast
import json
from typing import Any

import pytest
from parent_shim_kit import commit, new_repo


@pytest.mark.parametrize(
    "files", [[{}], [["src/a.py"]], ["src/a.py", {"k": 1}]], ids=["object", "list", "mixed"]
)
def test_an_allowed_files_entry_that_is_not_a_string_is_refused_by_code(files):
    from cairnwork.issue_task import IssueRefused, parse_task_block

    block = {
        "difficulty": "easy",
        "allowed_files": files,
        "verification": ["python3 -m pytest -q tests/test_calc.py"],
        "capability_ids": ["x"],
    }
    try:
        parse_task_block(f"```eia-task\n{json.dumps(block)}\n```")
        got: Any = "accepted"
    except IssueRefused as exc:
        got = exc.code
    except TypeError as exc:
        got = f"raised TypeError: {exc}"
    assert got == "TASK_ALLOWED_FILES_INVALID"


@pytest.mark.parametrize("depth", [5_000, 200_000])
def test_a_conftest_nested_too_deeply_is_refused_as_unparsable(tmp_path, depth):
    from cairnwork.conftest_check import TestCommitRejected, check_conftests

    repo = new_repo(tmp_path / "r")
    base = commit(repo, {"tests/test_a.py": "def test_a(): pass\n"})
    test_commit = commit(repo, {"tests/conftest.py": "LIMIT = " + "1 + " * depth + "1\n"})
    try:
        check_conftests(repo, base, test_commit, ["tests/conftest.py"])
        got: Any = "accepted"
    except TestCommitRejected as exc:
        got = exc.code
    except (RecursionError, MemoryError) as exc:
        got = f"raised {type(exc).__name__}"
    # 5,000: parsed by some Pythons and then judged on content; either way a coded refusal
    allowed = {"TEST_COMMIT_UNPARSABLE"} | (
        {"TEST_COMMIT_CONFTEST_STATIC"} if depth == 5_000 else set()
    )
    assert got in allowed


@pytest.mark.parametrize(
    "text",
    [
        "pytest_plugins = []\npytest_plugins += ['tests.helper']\n",
        "pytest_plugins = []\npytest_plugins.append('tests.helper')\n",
        "pytest_plugins = []\npytest_plugins.extend(['tests.helper'])\n",
        "pytest_plugins = []\npytest_plugins[:] = ['tests.helper']\n",
        "pytest_plugins = ['json'] + ['tests.helper']\n",
        "pytest_plugins = 'json,tests.helper'\n",
        "pytest_plugins = [*['tests.helper']]\n",
        "pytest_plugins, other = ['tests.helper'], 1\n",
    ],
    ids=["augmented", "append", "extend", "slice", "added", "comma", "starred", "unpacked"],
)
def test_every_way_of_filling_pytest_plugins_is_followed(text):
    from cairnwork.conftest_reach import reached_change

    trees = {"tests/helper.py": ast.parse("")}
    conftest = "tests/sub/conftest.py"
    got = reached_change(
        conftest,
        ast.parse(text),
        frozenset(trees),
        frozenset(trees) | {conftest},
        trees.__getitem__,
    )
    assert got == "tests/helper.py"


@pytest.mark.parametrize(
    "files",
    [
        {"pytest.toml": "[pytest]\n", "pytest.ini": "[pytest]\n"},
        {".pytest.toml": "[pytest]\n", ".pytest.ini": "[pytest]\n"},
        {
            "pyproject.toml": '[tool.pytest]\nminversion = "9"\n'
            "[tool.pytest.ini_options]\ntestpaths = ['tests']\n"
        },
    ],
    ids=["toml-and-ini", "dotted-toml-and-ini", "both-pyproject-tables"],
)
def test_a_base_config_pytest_versions_read_differently_is_refused(tmp_path, files):
    from cairnwork.pytest_config import PytestConfigError, base_settings

    repo = new_repo(tmp_path / "r")
    base = commit(repo, files)
    try:
        got: Any = f"read from {base_settings(repo, base).source}"
    except PytestConfigError as exc:
        got = exc.code
    assert got == "PYTEST_CONFIG_ERROR"


@pytest.mark.parametrize("name", ["pytest.ini", "tox.ini"])
def test_a_default_section_does_not_supply_python_files(tmp_path, name):
    from cairnwork.pytest_config import configured_python_files

    repo = new_repo(tmp_path / "r")
    base = commit(repo, {name: "[DEFAULT]\npython_files = check_*.py\n[pytest]\n"})
    assert configured_python_files(repo, base) == ()


@pytest.mark.parametrize(
    "root", ["tests/unit", "pkg/tests/unit", "test/deep/er"], ids=["top", "package", "two-down"]
)
def test_a_nested_test_root_is_refused_naming_the_directory_to_list(root):
    from cairnwork.issue_task import check_test_roots

    with pytest.raises(ValueError) as caught:
        check_test_roots([root])
    parts = root.split("/")
    near = "/".join(parts[: max(i for i, p in enumerate(parts) if p in ("tests", "test")) + 1])
    assert f"it is inside {near!r}, so list {near!r} instead" in str(caught.value)

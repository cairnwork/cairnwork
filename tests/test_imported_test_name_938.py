"""cw#2223: importing a ``Test*`` helper class (``TestClient``) must not make a new test file
unreadable, while an imported name pytest could collect is still refused (#925)."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cairnwork.deferred_tests import TestCommitRejected, new_tests

FILE = "tests/test_api.py"
BODY = "\n\ndef test_ping():\n    assert True\n"


def _commit(repo: Path, files: dict[str, str]) -> str:
    def git(*args: str) -> str:
        cmd = ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@t", *args]
        return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout.strip()

    if not (repo / ".git").exists():
        git("init", "-q")
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git("add", "-A")
    git("commit", "-qm", "c", "--allow-empty")
    return git("rev-parse", "HEAD")


def _new_tests(repo: Path, imports: str, base_files: dict[str, str] | None = None):
    base = _commit(repo, {"README": "x", **(base_files or {})})
    head = _commit(repo, {FILE: imports + BODY})
    return new_tests(repo, base, head, (FILE,))


@pytest.mark.parametrize(
    "imports",
    [
        "from fastapi.testclient import TestClient",
        "from starlette.testclient import TestClient",
        "from _pytest.reports import TestReport",
        "from pytest import TestReport",
    ],
)
def test_a_helper_class_pytest_never_collects_is_accepted(tmp_path: Path, imports: str) -> None:
    assert _new_tests(tmp_path, imports) == {f"{FILE}::test_ping"}


@pytest.mark.parametrize(
    "imports",
    [
        "from shared_checks import TestShared",
        "from shared_checks import TestClient",
        "from .testclient import TestClient",
        "from fastapi.testclient import TestSuite",
        "from fastapi.testclient import TestClient as TestOther",
        "from fastapi.testclient import TestClient, TestSuite",
        "from fastapi.testclient import TestSuite as TestClient",
    ],
)
def test_an_imported_name_pytest_could_collect_is_refused(tmp_path: Path, imports: str) -> None:
    with pytest.raises(TestCommitRejected) as caught:
        _new_tests(tmp_path, imports)
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"


def test_a_helper_module_the_tree_may_shadow_is_refused(tmp_path: Path) -> None:
    with pytest.raises(TestCommitRejected) as caught:
        _new_tests(
            tmp_path,
            "from fastapi.testclient import TestClient",
            {"fastapi/testclient.py": "class TestClient:\n    def test_x(self):\n        pass\n"},
        )
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"

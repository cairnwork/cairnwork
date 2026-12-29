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


SUITE = "class Suite:\n    def test_x(self):\n        assert True\n"


def test_a_second_alias_onto_the_helper_name_is_refused(tmp_path: Path) -> None:
    """Bypass 1e: the same statement binds ``TestReport`` again from a name the file planted."""
    imports = f"import pytest\n{SUITE}pytest.Planted = Suite\n"
    imports += "from pytest import TestReport, Planted as TestReport"
    with pytest.raises(TestCommitRejected) as caught:
        _new_tests(tmp_path, imports)
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"


@pytest.mark.parametrize(
    "entry", ["fastapi.pyc", "fastapi.cpython-312-darwin.so", "fastapi", "lib/fastapi.pyd"]
)
def test_any_importable_tree_entry_shadows_the_helper_module(tmp_path: Path, entry: str) -> None:
    """Bypasses 2h (a suffix-less symlink to a package) and 2n (a sourceless ``.pyc``)."""
    with pytest.raises(TestCommitRejected) as caught:
        _new_tests(tmp_path, "from fastapi.testclient import TestClient", {entry: "x"})
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"


def test_a_symlinked_helper_package_is_refused(tmp_path: Path) -> None:
    (tmp_path / "vendor" / "shim").mkdir(parents=True)
    (tmp_path / "vendor" / "shim" / "testclient.py").write_text(SUITE)
    (tmp_path / "fastapi").symlink_to("vendor/shim")
    with pytest.raises(TestCommitRejected) as caught:
        _new_tests(tmp_path, "from fastapi.testclient import TestClient")
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"


@pytest.mark.parametrize("entry", ["pytest.ini", "fastapi.md", "docs/starlette.txt"])
def test_a_non_importable_file_does_not_shadow(tmp_path: Path, entry: str) -> None:
    imports = "from pytest import TestReport\nfrom fastapi.testclient import TestClient"
    assert _new_tests(tmp_path, imports, {entry: "x"}) == {f"{FILE}::test_ping"}


RUNTIME = [  # bypasses 1ab, 3e, 2k, 2j: run-time writes the AST reader cannot see
    (f"import pytest\n{SUITE}put = setattr\nput(pytest, 'Test' + 'Report', Suite)\n", {}),
    ("import checks\n", {"checks.py": f"{SUITE}import pytest\npytest.TestReport = Suite\n"}),
    ("", {"conftest.py": f"{SUITE}import pytest\npytest.TestReport = Suite\n"}),
]


@pytest.mark.xfail(strict=True, reason="pre-existing for TestCase too; deferred_collected (#974)")
@pytest.mark.parametrize(("prefix", "base"), RUNTIME)
def test_a_run_time_write_is_left_to_the_collect_check(tmp_path, prefix, base) -> None:
    with pytest.raises(TestCommitRejected):
        _new_tests(tmp_path, prefix + "from pytest import TestReport", base)

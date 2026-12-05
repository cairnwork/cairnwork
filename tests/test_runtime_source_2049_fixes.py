"""#2049 fixes: an unreadable git diff refuses, and a loaded file whose case differs from the git
path (case-insensitive filesystem) is still matched; a case-sensitive one never is."""

import os
import subprocess
import types
from pathlib import Path

import pytest
from test_runtime_source import judged

from cairnwork import runtime_source as rs
from cairnwork.collected_names import CollectedRecord
from cairnwork.gitcmd import GitCommandError


def _insensitive(tmp: Path) -> bool:
    (tmp / "probeCase").write_text("x")
    return (tmp / "PROBECASE").exists()


@pytest.mark.parametrize(
    "error",
    [
        GitCommandError("git diff timed out"),
        GitCommandError("git config failed"),
        subprocess.TimeoutExpired("git", 1),
        OSError("git missing"),
    ],
)
def test_unreadable_git_diff_refuses(monkeypatch: pytest.MonkeyPatch, error: Exception) -> None:
    def boom(task, judged_):
        raise error

    monkeypatch.setattr(rs, "_changed", boom)
    result = types.SimpleNamespace(failure_evidence=[])
    out = rs.refusal("", [], None, "x", [], result)
    assert out.startswith("RUNTIME_RECORD_UNAVAILABLE")


def _record(root: Path, loaded: str) -> CollectedRecord:
    lib = str(root / "lib" / "colorsys.py")
    files = (("colorsys", lib), ("helper", str(root / loaded)))
    return CollectedRecord(
        names=frozenset(),
        plugins=(),
        sys_path=(),
        sys_path_finish=(),
        root=str(root),
        loaded_start=(),
        loaded_finish=files,
        imports=tuple((f, ()) for _, f in files),
    )


def _tree(root: Path) -> None:
    for name in ("lib/colorsys.py", "src/helper.py", "tests/test_regression.py"):
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("X=1\n")


@pytest.mark.parametrize("spelling", ["SRC/helper.py", "Src/helper.py", "sRC/HELPER.py"])
def test_mixed_case_loaded_path_is_refused_on_insensitive_fs(tmp_path: Path, spelling: str) -> None:
    if not _insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem")
    _tree(tmp_path)
    found = rs.judge(_record(tmp_path, spelling), {"src/helper.py"}, ["tests/test_regression.py"])
    assert found.refuse == ("src/helper.py",)


def test_case_sensitive_fs_does_not_misrefuse(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path)
    monkeypatch.setattr(rs, "_case_insensitive", lambda root: False)  # a Linux checkout
    assert not (tmp_path / "SRC").exists() or _insensitive(tmp_path)
    found = rs.judge(_record(tmp_path, "SRC/helper.py"), {"src/helper.py"}, ["tests/x.py"])
    assert found.refuse == ()


def test_conftest_sys_path_src_in_capitals_is_refused(tmp_path: Path) -> None:
    if not _insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem")
    conf = (
        "import os, sys\nr = os.path.dirname(os.path.abspath(__file__))\n"
        "sys.path.insert(0, os.path.join(r, 'SRC'))\nimport helper, colorsys\n"
    )
    base = {
        "conftest.py": conf,
        "pytest.ini": "[pytest]\n",
        "src/helper.py": "X=1\n",
        "colorsys.py": "X=1\n",
    }
    hidden = {"tests/test_regression.py": "def test_r():\n    pass\n"}
    found = judged(tmp_path / "w", base, {"src/helper.py": "X=2\n"}, hidden)
    assert found.refuse == ("src/helper.py",)


def _raise_oserror(a, b):
    raise OSError("stat failed")


def test_samefile_oserror_is_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _tree(tmp_path)
    monkeypatch.setattr(rs, "_case_insensitive", lambda root: True)
    monkeypatch.setattr(os.path, "samefile", _raise_oserror)
    found = rs.judge(_record(tmp_path, "SRC/helper.py"), {"src/helper.py"}, ["tests/x.py"])
    assert found.refuse == ("src/helper.py",)


def test_loaded_file_deleted_after_load_is_refused(tmp_path: Path) -> None:
    if not _insensitive(tmp_path):
        pytest.skip("case-sensitive filesystem")
    conf = (
        "import os, sys\nr = os.path.dirname(os.path.abspath(__file__))\n"
        "sys.path.insert(0, os.path.join(r, 'SRC'))\nimport helper, colorsys\n"
        "os.remove(os.path.join(r, 'src', 'helper.py'))\n"
    )
    base = {
        "conftest.py": conf,
        "pytest.ini": "[pytest]\n",
        "src/helper.py": "X=1\n",
        "colorsys.py": "X=1\n",
    }
    hidden = {"tests/test_regression.py": "def test_r():\n    pass\n"}
    found = judged(tmp_path / "w", base, {"src/helper.py": "X=2\n"}, hidden)
    assert found.refuse == ("src/helper.py",)


def test_missing_mixed_case_path_is_refused_when_fs_is_insensitive(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _tree(tmp_path)
    monkeypatch.setattr(rs, "_case_insensitive", lambda root: True)
    monkeypatch.setattr(os.path, "samefile", _raise_oserror)  # SRC/helper.py is missing
    found = rs.judge(_record(tmp_path, "SRC/helper.py"), {"src/helper.py"}, ["tests/x.py"])
    assert found.refuse == ("src/helper.py",)


def test_detector_swaps_case_of_the_root(tmp_path: Path) -> None:
    assert rs._case_insensitive(str(tmp_path)) is _insensitive(tmp_path)
    assert rs._case_insensitive(str(tmp_path / "nonexistent-dir")) is False

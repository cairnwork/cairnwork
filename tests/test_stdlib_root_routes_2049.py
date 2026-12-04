"""#2049: a stdlib-named member reached through a symlink, or a submodule of a stdlib-named package,
is judged like the modified stdlib-named member of #2035 (refused only under a doctest launcher)."""

import os
import subprocess
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_candidate_stdlib_root_1829 import BODY, ENV

LAUNCHER = {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n"}


class Link(str):
    """A symlink whose target is this string."""


class RawLink(bytes):
    """A symlink whose target bytes are not UTF-8, so git's link table cannot be read as text."""


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
        env=ENV,
    )
    return done.stdout.strip()


def _write(repo: Path, files: dict) -> None:
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_dir() and not target.is_symlink() and not any(target.iterdir()):
            target.rmdir()  # a directory emptied by a delete in this change, now replaced
        if target.is_symlink() or target.exists():
            target.unlink()
        if content is None:
            continue
        if isinstance(content, RawLink):
            os.symlink(bytes(content), target)
        elif isinstance(content, Link):
            target.symlink_to(str(content))
        else:
            target.write_text(content)


def _gate(tmp_path: Path, base_files: dict, cand_files: dict, allowed: list[str]) -> str:
    """Commit base, then the candidate change; return the gate's reason or ''."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, base_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate", "--allow-empty")
    cand = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base, cand, allowed)
    except CandidateRejected as exc:
        return str(exc)
    return ""


# route 2: the base's stdlib-named member is a symlink, and the candidate edits its target
ROUTE2_FILE = (
    {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/impl.py": "VALUE = 1\n",
        "pkg/json.py": Link("impl.py"),
    },
    {"pkg/impl.py": "VALUE = 2\n"},
    ["pkg/impl.py"],
)
ROUTE2_DIR = (
    {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/real/__init__.py": "VALUE = 1\n",
        "pkg/json": Link("real"),
    },
    {"pkg/real/__init__.py": "VALUE = 2\n"},
    ["pkg/real/__init__.py"],
)
# route 3: the candidate edits or adds a submodule of a package named like a standard-library module
ROUTE3_MODIFY = (
    {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/json/__init__.py": "from .decoder import *\n",
        "pkg/json/decoder.py": "VALUE = 1\n",
    },
    {"pkg/json/decoder.py": "VALUE = 2\n"},
    ["pkg/json/decoder.py"],
)
ROUTE3_ADD = (
    {**LAUNCHER, "pkg/__init__.py": "", "pkg/json/__init__.py": ""},
    {"pkg/json/tool.py": BODY},
    ["pkg/json/tool.py"],
)


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(ROUTE2_FILE, id="symlink-file"),
        pytest.param(ROUTE2_DIR, id="symlink-dir"),
        pytest.param(ROUTE3_MODIFY, id="submodule-modify"),
        pytest.param(ROUTE3_ADD, id="submodule-add"),
    ],
)
def test_stdlib_root_route_is_refused_under_launcher(tmp_path, shape):
    base, change, allowed = shape
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, change, allowed)


@pytest.mark.parametrize(
    "shape",
    [
        pytest.param(ROUTE2_FILE, id="symlink-file"),
        pytest.param(ROUTE2_DIR, id="symlink-dir"),
        pytest.param(ROUTE3_MODIFY, id="submodule-modify"),
        pytest.param(ROUTE3_ADD, id="submodule-add"),
    ],
)
def test_stdlib_root_route_without_launcher_is_allowed(tmp_path, shape):
    base, change, allowed = shape
    base = {k: v for k, v in base.items() if k not in LAUNCHER}
    assert _gate(tmp_path, base, change, allowed) == ""


def test_symlink_to_non_stdlib_member_stays_allowed(tmp_path):
    base = {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/impl.py": "VALUE = 1\n",
        "pkg/alias.py": Link("impl.py"),
    }
    assert _gate(tmp_path, base, {"pkg/impl.py": "VALUE = 2\n"}, ["pkg/impl.py"]) == ""


def test_submodule_of_non_stdlib_package_stays_allowed(tmp_path):
    base = {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/tools/__init__.py": "from .decoder import *\n",
        "pkg/tools/decoder.py": "VALUE = 1\n",
    }
    change = {"pkg/tools/decoder.py": "VALUE = 2\n"}
    assert _gate(tmp_path, base, change, ["pkg/tools/decoder.py"]) == ""


def test_deleting_submodule_of_stdlib_named_package_stays_allowed(tmp_path):
    base = {
        **LAUNCHER,
        "pkg/__init__.py": "",
        "pkg/json/__init__.py": "",
        "pkg/json/tool.py": BODY,
    }
    assert _gate(tmp_path, base, {"pkg/json/tool.py": None}, ["pkg/json/tool.py"]) == ""


# a stdlib-named directory link whose target is not UTF-8: the link table cannot be read as text
# (a .py-named link would be parsed as source and fail closed on its own, so it is not used here)
UNREADABLE = {
    "pkg/__init__.py": "",
    "pkg/impl.py": "VALUE = 1\n",
    "pkg/json": RawLink(b"\xff\xfe"),
}


def test_unreadable_stdlib_link_without_launcher_is_not_refused(tmp_path):
    assert _gate(tmp_path, dict(UNREADABLE), {"pkg/impl.py": "VALUE = 2\n"}, ["pkg/impl.py"]) == ""


def test_unreadable_stdlib_link_with_launcher_is_refused(tmp_path):
    base = {**LAUNCHER, **UNREADABLE}
    change = {"pkg/impl.py": "VALUE = 2\n"}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, change, ["pkg/impl.py"])

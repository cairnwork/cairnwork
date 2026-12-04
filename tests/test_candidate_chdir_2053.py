"""Issue #2053: a working-directory change counts as a path change for the sys.path gate."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

BASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _run(repo, files, shadow=True):
    commit_change(repo, BASE)
    base = git(repo, "rev-parse", "HEAD")
    changes = dict(files)
    if shadow:
        changes["deep/calc.py"] = "VALUE = 2\n"
    for name, data in changes.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(data)
    candidate = commit_change(repo, None)
    allowed = git(repo, "diff", "--name-only", base, candidate).split()
    refuse_new_sys_path_mutation(repo, base, candidate, allowed)


BLOCK = [
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x():\n    os.chdir('shadow')\n    import calc\n"},
        id="py-os-chdir-relative",
    ),
    pytest.param(
        {"tests/test_c.py": "from os import chdir\n\ndef test_x():\n    chdir('shadow')\n"},
        id="py-from-os-chdir",
    ),
    pytest.param(
        {"tests/test_c.py": "import contextlib\n\ndef test_x():\n    with contextlib.chdir('shadow'):\n        pass\n"},
        id="py-contextlib-chdir",
    ),
    pytest.param(
        {"tests/test_c.py": "import os\n\ndef test_x(fd):\n    os.fchdir(fd)\n"},
        id="py-fchdir",
    ),
    pytest.param(
        {"tests/test_chdir.txt": ">>> import os\n>>> os.chdir('shadow')\n"},
        id="txt-doctest-chdir",
    ),
]

PASS = [
    pytest.param(
        {"test_c.py": "import os\n\ndef test_x(tmp_path):\n    os.chdir(tmp_path)\n"},
        id="chdir-tmp-path",
    ),
    pytest.param(
        {"test_c.py": "def test_x(monkeypatch, tmp_path):\n    monkeypatch.chdir(tmp_path)\n"},
        id="monkeypatch-chdir",
    ),
    pytest.param(
        {"test_c.py": "def test_x(tmp_path):\n    (tmp_path / 'd.txt').write_text('x')\n"},
        id="no-chdir-no-signal",
    ),
]


@pytest.mark.parametrize("files", BLOCK)
def test_chdir_with_shadow_is_refused(repo, files):
    with pytest.raises(CandidateRejected):
        _run(repo, files)


@pytest.mark.parametrize("files", PASS)
def test_chdir_without_shadow_passes(repo, files):
    _run(repo, files, shadow=False)


def test_chdir_with_shadow_but_no_chdir_signal_passes(repo):
    _run(repo, {"tests/test_c.py": "def test_x(tmp_path):\n    assert tmp_path\n"})

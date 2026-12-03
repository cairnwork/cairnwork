"""Round 3 regressions for #1973's stdlib root gate."""

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected
from tests.test_candidate_stdlib_root_1829 import _git, _write

BODY = "X = 1\n"


def _gate_with_test_commit(tmp_path, candidate_files, test_files):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, {"pkg/__init__.py": "", "tests/test_base.py": "def test_x(): pass\n"})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    base = _git(repo, "rev-parse", "HEAD")
    _write(repo, candidate_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    candidate = _git(repo, "rev-parse", "HEAD")
    _write(repo, test_files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "tests")
    test_commit = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(
            repo, base, candidate, list(candidate_files), test_commit=test_commit
        )
    except CandidateRejected as exc:
        return str(exc)
    return ""


@pytest.mark.parametrize("command", ["", "   "])
def test_empty_os_system_command_fails_closed(tmp_path, command):
    reason = _gate_with_test_commit(
        tmp_path,
        {"pkg/html.py": BODY},
        {"tests/test_launch.py": f"import os\nos.system({command!r})\n"},
    )
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


def test_identical_blob_import_is_attributed_to_test_path(tmp_path):
    reason = _gate_with_test_commit(
        tmp_path,
        {"pkg/html.py": BODY, "pkg/x.py": "import html\n"},
        {"tests/test_import.py": "import html\n"},
    )
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


@pytest.mark.parametrize(
    "source",
    [
        "import os\nos.spawnv(os.P_WAIT, 'python3', ['python3', 'pkg/x.py'])\n",
        "import posix\nposix.system('python3 pkg/x.py')\n",
        "import pty\npty.spawn(['python3', 'pkg/x.py'])\n",
        "import subprocess\nsubprocess.getoutput('python3 pkg/x.py')\n",
        "import asyncio\nasyncio.create_subprocess_exec('python3', 'pkg/x.py')\n",
        "import ctypes\nctypes.CDLL(None).system(b'python3 pkg/x.py')\n",
        "from subprocess import *\nrun(['python3', 'pkg/x.py'])\n",
        "import subprocess\ngetattr(subprocess, 'ru'+'n')(['python3', 'pkg/x.py'])\n",
        "import subprocess\nsubprocess.run(['bash', '-c', 'python3 pkg/x.py'])\n",
        "import os\nos.system('cd pkg && python3 -c \\\"import html\\\"')\n",
        "exec(open('pkg/x.py').read())\n",
    ],
)
def test_test_commit_launcher_word_signals_fail_closed(tmp_path, source):
    reason = _gate_with_test_commit(
        tmp_path,
        {"pkg/html.py": BODY, "pkg/x.py": "import html\n"},
        {"tests/test_launch.py": source},
    )
    assert "CANDIDATE_SYS_PATH_MUTATION" in reason


@pytest.mark.parametrize(
    "source",
    [
        "import math\ndef test_x(): assert math.pi > 3\n",
        "def test_x():\n    assert 2 + 2 == 4\n",
        "# test fixture remains inert\nVALUE = 'ordinary'\n",
    ],
)
def test_honest_test_commit_sources_still_pass(tmp_path, source):
    assert (
        _gate_with_test_commit(tmp_path, {"pkg/html.py": BODY}, {"tests/test_honest.py": source})
        == ""
    )

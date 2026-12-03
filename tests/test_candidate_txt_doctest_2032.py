"""Issue #2032: scan collected text doctests for import path changes."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected


@pytest.mark.parametrize(
    ("files", "changed_module", "blocked"),
    [
        pytest.param(
            {"tests/test_path.txt": ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n"},
            True,
            True,
            id="default-test-txt-doctest-shadow",
        ),
        pytest.param(
            {
                "pytest.ini": "[pytest]\ndoctest_glob = guide.txt\n",
                "tests/guide.txt": ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n",
            },
            True,
            True,
            id="configured-doctest-glob",
        ),
        pytest.param(
            {"tests/test_broken.txt": ">>> import sys\n>>> sys.path.insert(\n"},
            False,
            True,
            id="unparseable-doctest-source",
        ),
        pytest.param(
            {"tests/test_plain.txt": "Ordinary documentation.\n"}, False, False, id="no-doctest"
        ),
        pytest.param(
            {"tests/test_safe.txt": ">>> value = 1\n>>> value + 1\n"},
            False,
            False,
            id="safe-doctest",
        ),
        pytest.param(
            {"tests/guide.txt": ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n"},
            False,
            False,
            id="nonmatching-text-name",
        ),
    ],
)
def test_text_doctest_sys_path_gate(repo, files, changed_module, blocked):
    commit_change(repo, {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"})
    base = git(repo, "rev-parse", "HEAD")
    if changed_module:
        files["deep/calc.py"] = "VALUE = 2\n"
    candidate = commit_change(repo, files)
    allowed = git(repo, "diff", "--name-only", base, candidate).split()
    if blocked:
        with pytest.raises(CandidateRejected) as got:
            refuse_new_sys_path_mutation(repo, base, candidate, allowed)
        if files.get("tests/test_broken.txt"):
            assert got.value.code == "UNREADABLE_CHANGE"
        else:
            assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"
    else:
        refuse_new_sys_path_mutation(repo, base, candidate, allowed)

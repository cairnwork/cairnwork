"""Reviewer must-block / must-pass list for PR #2072 (copy into tests/ as a parametrised test)."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import _chdir_uses, refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

BASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}
T = ">>> from pathlib import Path\n>>> Path.cwd().name\n'deep'\n"


def _run(repo, files, base_extra=None):
    commit_change(repo, {**BASE, **(base_extra or {})})
    base = git(repo, "rev-parse", "HEAD")
    for name, data in {**files, "deep/calc.py": "VALUE = 2\n"}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(data)
    cand = commit_change(repo, None)
    allowed = git(repo, "diff", "--name-only", base, cand).split()
    refuse_new_sys_path_mutation(repo, base, cand, allowed)


# each of these was run with `pytest --doctest-modules` on head e6dc8c81 and really changed the cwd
MUST_BLOCK = {
    "doc-escaped-name": "def f():\n    \">>> import os\\n>>> os.\\x63hdir('deep')\\n\"\n",
    "doc-named-escape": "def f():\n    \">>> import os\\n>>> os.\\N{LATIN SMALL LETTER C}hdir('deep')\\n\"\n",  # noqa: E501
    "doc-escaped-prompt": "def f():\n    \"\\x3e\\x3e\\x3e import os\\n\\x3e\\x3e\\x3e os.chdir('deep')\\n\"\n",  # noqa: E501
    "doc-word-split-by-implicit-concat": 'def f():\n    ">>> import os\\n>>> os.c" "hdir(\'deep\')\\n"\n',  # noqa: E501
    "doc-assign-fstring": "__doc__ = f\">>> import os\\n>>> os.chdir('deep')\\n\"\n",
    "doc-assign-replace": '__doc__ = ">>> import os\\n>>> os.cXhdir(\'deep\')\\n".replace("X", "")\n',  # noqa: E501
    "doc-assign-percent": '__doc__ = ">>> import os\\n>>> os.%s(\'deep\')\\n" % "chdir"\n',
    "doc-assign-chr": '__doc__ = ">>> import os\\n>>> os." + chr(99) + "hdir(\'deep\')\\n"\n',
    "doc-assign-bytes-decode": '__doc__ = b">>> import os\\n>>> os.ch" b"dir(\'deep\')\\n".decode()\n',  # noqa: E501
}
# must stay passing (no cwd change)
MUST_PASS = {
    "getcwd-only": "import os\n\ndef test_x():\n    assert os.getcwd()\n",
    "comment-mentions-chdir": "# never os.chdir here\ndef test_x():\n    assert True\n",
    "plain-string-mentions-chdir": "def test_x():\n    assert 'use --chdir'\n",
    "capital-Chdir-class": "class TestChdirLess:\n    def test_x(self):\n        assert True\n",
}


@pytest.mark.parametrize("src", MUST_BLOCK.values(), ids=MUST_BLOCK.keys())
def test_must_block(repo, src):
    with pytest.raises(CandidateRejected):
        _run(repo, {"tests/test_c.py": src})


@pytest.mark.parametrize("src", MUST_PASS.values(), ids=MUST_PASS.keys())
def test_must_pass(repo, src):
    _run(repo, {"tests/test_c.py": src})


def test_chdir_scanner_fails_closed_on_tokenize_error():
    assert _chdir_uses(b"if True:\n    pass\n  pass\n") > 0

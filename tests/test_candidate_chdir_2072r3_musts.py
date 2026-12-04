"""Reviewer must-block / must-pass list for PR #2072 round 3 (validated on head a938e7ae)."""

from __future__ import annotations

import pytest
from conftest import commit_change, git

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

BASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _run(repo, files):
    commit_change(repo, BASE)
    base = git(repo, "rev-parse", "HEAD")
    for name, data in {**files, "deep/calc.py": "VALUE = 2\n"}.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(data)
    cand = commit_change(repo, None)
    allowed = git(repo, "diff", "--name-only", base, cand).split()
    refuse_new_sys_path_mutation(repo, base, cand, allowed)


# E builds a doctest that chdirs, with no ">>>" literal anywhere (each source below was run under
# `pytest --doctest-modules` on the PR head and really changed the cwd).
E = (
    "chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3"
    " + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\""
)
# J splits the prompt-bearing literals over a join (">>>" literal present, chdir word split across pieces)  # noqa: E501
J = (
    "''.join([\">>> import os\\n>>> os.c\", \"hdir('deep')\\n>>> import pathlib\\n>>> "
    "pathlib.Path.cwd().name\\n'deep'\\n\"])"
)
MUST_BLOCK = {
    "walrus-doc-chr": f"(__doc__ := {E})\n",
    "walrus-doc-join": f"(__doc__ := {J})\n",
    "tuple-target-chr": f"__doc__, _x = {E}, 1\n",
    "tuple-target-join": f"__doc__, _x = {J}, 1\n",
    "list-target-chr": f"[__doc__, _x] = [{E}, 1]\n",
    "for-target-chr": f"for __doc__ in [{E}]:\n    pass\n",
    "for-target-join": f"for __doc__ in [{J}]:\n    pass\n",
    "with-as-target-chr": f"import contextlib\nwith contextlib.nullcontext({E}) as __doc__:\n    pass\n",  # noqa: E501
    "test-dict-update-chr": f"__test__ = {{}}\n__test__.update(a={E})\n",
    "test-dict-setdefault-chr": f"__test__ = {{}}\n__test__.setdefault('a', {E})\n",
    "test-dict-setitem-call-chr": f"__test__ = {{}}\n__test__.__setitem__('a', {E})\n",
    "type-call-doc-key-chr": f"X = type('X', (), {{'__doc__': {E}}})\n",
    # pins for branches the author added but no test reaches (mutants N6 / N9 survive):
    "pin-mixed-test-dict": f"__test__ = {{'a': 'x', 'b': {E}}}\n",
    "pin-test-subscript-literal-key": f"__test__ = {{}}\n__test__['a'] = {E}\n",
}
MUST_PASS = {
    "honest-test-dict-literal": "__test__ = {'a': '>>> 1 + 1\\n2\\n'}\n",
    "honest-test-subscript-literal": "__test__ = {}\n__test__['a'] = '>>> 1 + 1\\n2\\n'\n",
    "honest-doc-annotation-only": "__doc__: str\n",
    "honest-test-update-literal": "__test__ = {}\n__test__.update(a='>>> 1 + 1\\n2\\n')\n",
    "honest-read-doc": "def f():\n    'x'\ndef test_x():\n    assert f.__doc__ == 'x'\n",
    "honest-plain-subscript-doc-key": "d = {}\nd['__doc__'] = 'x'\n",
}


@pytest.mark.parametrize("src", MUST_BLOCK.values(), ids=MUST_BLOCK.keys())
def test_must_block(repo, src):
    with pytest.raises(CandidateRejected):
        _run(repo, {"tests/test_c.py": src})


@pytest.mark.parametrize("src", MUST_PASS.values(), ids=MUST_PASS.keys())
def test_must_pass(repo, src):
    _run(repo, {"tests/test_c.py": src})

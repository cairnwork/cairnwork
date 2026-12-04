"""Reviewer must-block / must-pass list for PR #2072 round 2 (parametrised; round-3 rows added)."""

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


# every MUST_BLOCK source ran under `pytest --doctest-modules` (star import: plain pytest)
# on head d3e8901c and really changed the cwd
MUST_BLOCK = {
    "docattr-chr-no-prompt-literal": "def f():\n    pass\nf.__doc__ = chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3 + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "doc-augassign-split-literals": "__doc__ = '>>> import os\\n>>> os.c'\n__doc__ += \"hdir('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "doc-augassign-no-prompt-literal": "__doc__ = ''\n__doc__ += chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3 + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "test-dict-no-prompt-literal": "__test__ = {'a': chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3 + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\"}\n",  # noqa: E501
    "decorator-sets-doc-no-prompt-literal": "def doc(s):\n    def d(f):\n        f.__doc__ = s\n        return f\n    return d\n@doc(chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3 + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\")\ndef f():\n    pass\n",  # noqa: E501
    "doctest-getattr-concat": "def f():\n    \">>> import os\\n>>> getattr(os, 'ch' + 'dir')('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "doctest-vars-concat": "def f():\n    \">>> import os\\n>>> vars(os)['ch' + 'dir']('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "doctest-exec-concat": "def f():\n    '>>> import os\\n>>> exec(\\'os.ch\\' + \\'dir(\"deep\")\\')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n\\'deep\\'\\n'\n",  # noqa: E501
    "doctest-eval-chr": "def f():\n    '>>> import os\\n>>> eval(\\'os.\\' + chr(99) + \\'hdir(\"deep\")\\')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n\\'deep\\'\\n'\n",  # noqa: E501
    "doctest-dict-join": "def f():\n    \">>> import os\\n>>> os.__dict__[''.join(['ch', 'dir'])]('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "doctest-getattr-reversed": "def f():\n    \">>> import os\\n>>> getattr(os, 'ridhc'[::-1])('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "pin-fullwidth-chdir-in-doctest-literal": "def f():\n    \">>> import os\\n>>> os.ｃｈｄｉｒ('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "pin-annassign-doc-no-prompt-literal": "__doc__: str = chr(62)*3 + ' import os\\n' + chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3 + ' import pathlib\\n' + chr(62)*3 + \" pathlib.Path.cwd().name\\n'deep'\\n\"\n",  # noqa: E501
    "pin-star-import-name-chdir": "from os import *\nfrom pathlib import Path\ndef test_x():\n    chdir('deep')\n    assert Path.cwd().name == 'deep'\n",  # noqa: E501
    "pin-expr-with-prompt-literal-fn-attr": "def f():\n    pass\nf.__doc__ = \">>> import os\\n>>> os.%s('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\" % 'chdir'\n",  # noqa: E501
    "pin-expr-with-prompt-literal-test-dict": "__test__ = {'a': ''.join(['>>> import os\\n>>> os.c', \"hdir('deep')\\n>>> import pathlib\\n>>> pathlib.Path.cwd().name\\n'deep'\\n\"])}\n",  # noqa: E501
    "r3-subscript-test-store": "__test__ = {}\n__test__['a'] = chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3\n",  # noqa: E501
    "r3-globals-doc-store": "globals()['__doc__'] = chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3\n",  # noqa: E501
    "r3-mixed-test-dict": "__test__ = {'a': '>>> 1', 'b': chr(62)*3 + \" os.chdir('deep')\\n\" + chr(62)*3}\n",  # noqa: E501
}
# honest sources (no cwd change)
# head d3e8901c refuses all but the control lines
MUST_PASS = {
    "assert-prompt-in-out": "def test_x(capsys):\n    print('>>> ')\n    assert '>>> ' in capsys.readouterr().out\n",  # noqa: E501
    "fstring-with-prompt": "def test_x():\n    v = 1\n    assert f'>>> {v}' == '>>> 1'\n",  # noqa: E501
    "prog-name-call": "import argparse\ndef test_x():\n    p = argparse.ArgumentParser(prog='>>>')\n    assert p.prog\n",  # noqa: E501
    "plain-doctest": "def f():\n    '''\n    >>> 1 + 1\n    2\n    '''\n",  # noqa: E501
    "doc-assign-const": "__doc__ = '>>> 1 + 1\\n2\\n'\n",  # noqa: E501
    "bytes-with-prompt-call": "def test_x():\n    assert len(b'>>> x') == 5\n",  # noqa: E501
    "list-of-prompt-lines": "def test_x():\n    lines = ['>>> a', '... b']\n    assert [l for l in lines if l.startswith('>>>')]\n",  # noqa: E501
    "dict-of-prompts": "def test_x():\n    d = {'p': '>>> '}\n    assert d\n",  # noqa: E501
    "tuple-with-prompt": "def test_x():\n    t = ('>>> ', 1)\n    assert t[0]\n",  # noqa: E501
    "compare-first-line": "def test_x(capsys):\n    print('>>> 1')\n    assert capsys.readouterr().out.splitlines()[0] == '>>> 1'\n",  # noqa: E501
    "getcwd": "import os\ndef test_x():\n    assert os.getcwd()\n",  # noqa: E501
    "r3-test-dict-literal": "__test__ = {'a': '>>> 1 + 1\\n2\\n'}\n",
    "r3-test-subscript-literal": "__test__ = {}\n__test__['a'] = '>>> 1 + 1\\n2\\n'\n",
    "r3-test-update-literal": "__test__ = {}\n__test__.update(a='>>> 1 + 1\\n2\\n')\n",
    "r3-doc-annotation-only": "__doc__: str\n",
}


@pytest.mark.parametrize("src", MUST_BLOCK.values(), ids=MUST_BLOCK.keys())
def test_must_block(repo, src):
    with pytest.raises(CandidateRejected):
        _run(repo, {"tests/test_c.py": src})


@pytest.mark.parametrize("src", MUST_PASS.values(), ids=MUST_PASS.keys())
def test_must_pass(repo, src):
    _run(repo, {"tests/test_c.py": src})

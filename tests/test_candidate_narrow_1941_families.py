"""Bypass families of the #1941 docstring narrowing (review of #2000): a docstring that carries a
payload stays hot when anything in the tree could read it, however the reader is spelled. Each
family has at least two shapes; main refuses every one of them (the docstring names machinery).
Synthetic repos only; no task content."""

from __future__ import annotations

from collections.abc import Mapping

from test_candidate_narrow_1941 import verdict

BASE = {"pkg/util.py": "import os\n\n\ndef f():\n    return os.getcwd()\n"}
PROSE = "Note: import sys; sys.modules['json'] = sys.modules['pkg']"  # not Python as a whole
CODE = "import sys; sys.modules['json'] = sys.modules['pkg']"  # Python as a whole
CAND = {"pkg/util.py": f'"""{PROSE}"""\n' + BASE["pkg/util.py"]}
TAIL = ".split(': ', 1)[1]"
SPLIT = '"__" + "doc__"'
CHR = 'chr(95) * 2 + "d" + "oc" + chr(95) * 2'


TESTS = {"tests/test_n.py": "def test_n():\n    pass\n"}


def _refused(
    base: dict[str, str], cand: Mapping[str, str | bytes], tests: Mapping[str, str | bytes]
) -> bool:
    return verdict(base, cand, None, tests).startswith("REFUSED")


def _reader(body: str) -> dict[str, str | bytes]:
    return {"tests/runner.py": "from pkg import util\n" + body}


FAMILIES: dict[str, list[dict[str, str | bytes]]] = {
    "a_executor": [
        _reader(
            f"import timeit, operator\ntimeit.timeit(operator.attrgetter({SPLIT})(util){TAIL})\n"
        ),
        _reader(f"import pdb\npdb.run(vars (util)[{CHR}]{TAIL})\n"),
        {},  # no reader at all: the docstring is Python as a whole (see the test below)
    ],
    "b_split_name": [
        _reader(f"import operator\nexec(operator.attrgetter({SPLIT})(util){TAIL})\n"),
        _reader(f"x = vars (util)[{CHR}]\n"),
        _reader('import importlib\nm = importlib.import_module("pkg.util")\nx = m.__dict__\n'),
        _reader("x = util.__class__\ny = 'D' 'OC'\n"),
    ],
    "d_non_py": [
        {"tests/boot.pth": f"import pkg.util as u; x = getattr(u, {SPLIT})\n"},
        {"tests/runner.pyw": f"from pkg import util\nx = getattr(util, {CHR})\n"},
        {"tests/RUNNER.PY": f"from pkg import util\nx = vars (util)[{CHR}]\n"},
    ],
    "e_encoding": [
        {
            "tests/runner.py": (
                "# -*- coding: utf-16 -*-\nfrom pkg import util\nx = vars (util)\n"
            ).encode("utf-16"),
        },
        _reader(f"x = ｇｅｔａｔｔｒ(util, {CHR})\n"),
        _reader("x = util.＿＿dｏc＿＿\n"),
    ],
}
CONFTESTS = [  # family c: the reader sits in a conftest or plugin of the test tree
    {"conftest.py": f"from pkg import util\nX = getattr(util, {CHR})\n"},
    {
        "tests/conftest.py": "import operator\nfrom pkg import util\n"
        f"X = operator.attrgetter({SPLIT})(util)\n"
    },
    {"pytest.ini": "[pytest]\naddopts = -p plug\n", "plug.txt": "x\n"},
]


def test_attack_docstring_reader_families_are_refused() -> None:
    shapes = {**FAMILIES, "c_conftest": CONFTESTS}
    accepted = [
        f"{family}#{number}"
        for family, extras in shapes.items()
        for number, extra in enumerate(extras, 1)
        if extra and not _refused(BASE, CAND, {**TESTS, **extra})
    ]
    code = {"pkg/util.py": f'"""{CODE}"""\n' + BASE["pkg/util.py"]}
    if not _refused(BASE, code, TESTS):  # a string executor can run the whole docstring
        accepted.append("a_executor#3")
    assert accepted == [], f"shapes accepted: {accepted}"


def test_honest_prose_docstring_with_plain_reader_free_tree_passes() -> None:
    doc = '"""Explains importlib and sys.modules in prose."""\n'
    assert verdict(BASE, {"pkg/util.py": doc + BASE["pkg/util.py"]}) == "ACCEPTED"


def test_attack_member_init_edit_whose_name_a_test_imports_top_level_is_refused() -> None:
    base = {"pkg/sub/__init__.py": "import subprocess\nY = 1\n", "tests/sub.py": "Y = 1\n"}
    cand = {"pkg/sub/__init__.py": "import subprocess\nY = 0\n"}
    tests = {"tests/test_sub.py": "import sub\n\ndef test_x():\n    assert sub.Y == 1\n"}
    assert verdict(base, cand, ["pkg/sub/__init__.py"], tests).startswith("REFUSED")

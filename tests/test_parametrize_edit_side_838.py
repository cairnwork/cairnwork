"""#2223: a parametrize edit is not shown when the lost case can come from elsewhere: another
changed file, a ``pytest`` that is not the imported one, or changed import-time code."""

import pytest
from conftest import commit_change
from test_p2p_nodes import CALC, CONFTEST, MUL, MUL_TEST, _run
from test_parametrize_edit_838 import CASES, GEN, ONE, TWO, run


@pytest.mark.parametrize(
    "changed",
    [
        ("t.py", "tests/test_cases.py"),
        ("t.py", "tests/test_other.py"),
        ("t.py", "tests/cases_h.py"),
        ("t.py", "tests/cases.json"),
        None,
    ],
    ids=["imported-test-module", "other-test-module", "helper", "data-file", "no-fact"],
)
def test_a_case_edit_with_another_changed_file_stays_dropped(changed):
    got = run(TWO, ONE, "test_a[2]", "test_a[1]", changed=changed)
    assert got == (set(), {"t.py::test_a[2]"})


SHIM = (
    "import pytest as _p\nclass pytest:\n    class mark:\n        @staticmethod\n"
    "        def parametrize(n, v):\n            return _p.mark.parametrize(n, v)\n"
)
REBOUND = {
    "class": SHIM,
    "import-as": "import shim as pytest\n",
    "from-import": "from shim import pytest\n",
    "star": "import pytest\nfrom shim import *\n",
    "assigned": "import pytest\npytest = pytest\n",
    "mark-replaced": "import pytest\npytest.mark = M\n",
    "parametrize-replaced": "import pytest\npytest.mark.parametrize = f\n",
    "replaced-in-a-function": "import pytest\ndef f():\n    pytest.mark = M\nf()\n",
    "alias-replaced": "import pytest\nm = pytest.mark\nm.parametrize = f\n",
    "setattr": "import pytest\nsetattr(pytest.mark, 'parametrize', f)\n",
    "module-entry": "import sys\nsys.modules['pytest'] = M\nimport pytest\n",
    "match-rest": "import pytest\nmatch M:\n    case {**pytest}:\n        pass\n",
    "nonlocal": (
        "import pytest\ndef f():\n    import pytest\n    def g():\n        nonlocal pytest\n"
    ),
}


@pytest.mark.parametrize("shape", sorted(REBOUND))
def test_a_case_edit_under_another_pytest_stays_dropped(shape):
    base, test = (REBOUND[shape] + CASES.format(v).removeprefix("import pytest\n")
                  for v in ("[1, 2]", "(1, 2)"))  # fmt: skip
    assert run(base, test, "test_a[2]", "test_a[1]") == (set(), {"t.py::test_a[2]"})


@pytest.mark.parametrize(
    "head",
    ["import pytest\nfrom pytest import mark\n", "import pytest as pytest\n"],
    ids=["from-pytest-import", "import-as-itself"],
)
def test_a_case_edit_under_the_imported_pytest_is_removed(head):
    base, test = (head + CASES.format(v) for v in ("[1, 2]", "[1]"))
    assert run(base, test, "test_a[2]", "test_a[1]") == ({"t.py::test_a[2]"}, set())


OTHER = ONE + "def test_b({}):\n    pass\n"
RUNS_CODE = {
    "own-call": CASES.format("[CASES.pop()]"),
    "own-condition": CASES.format("[1 if CASES.pop() else 1]"),
    "own-walrus": CASES.format("[(x := 1)]"),
    "own-starred": CASES.format("[*CASES]"),
    "own-attribute": CASES.format("[helpers.one]"),
    "own-negated-name": CASES.format("[-CASES]"),
    "own-ids-function": CASES.format("[1], ids=trim"),
    "own-positional-ids": CASES.format("[1], False, trim"),
    "own-default": ONE.replace("test_a(n)", "test_a(n, m=CASES.pop())"),
    "other-default": OTHER.format("x=CASES.pop()"),
    "other-keyword-default": OTHER.format("*, x=CASES.pop()"),
    "other-annotation": OTHER.format("x: CASES.pop()"),
    "other-decorator": ONE + "@CASES.pop\ndef test_b():\n    pass\n",
    "method-default": ONE + "class Helper:\n    def test_b(self, x=CASES.pop()):\n        pass\n",
    "other-vararg-annotation": OTHER.format("*a: CASES.pop()"),
    "other-kwarg-annotation": OTHER.format("**k: CASES.pop()"),
    "other-return-annotation": ONE + "def test_b() -> CASES.pop():\n    pass\n",
    "other-async-default": ONE + "async def test_b(x=CASES.pop()):\n    pass\n",
    # keywords that unpack, or hand pytest an object it calls or iterates (#2325 review)
    "kwargs-name": CASES.format("[1], **KWARGS"),
    "kwargs-literal": CASES.format("[1], **()"),
    "ids-builtin": CASES.format("[1], ids=str"),
    "ids-pytest-attribute": CASES.format("[1], ids=pytest.trim"),
    "values-name": CASES.format("GEN"),
    "values-keyword-name": CASES.replace("{}", "argvalues=GEN").format(),
    "element-name": CASES.format("[1, OBJ]"),
    "param-name": CASES.format("[pytest.param(OBJ)]"),
    "param-kwargs": CASES.format("[pytest.param(1, **KWARGS)]"),
    "param-marks-name": CASES.format("[pytest.param(1, marks=MARKS)]"),
    "indirect-name": CASES.format("[1], indirect=FLAG"),
    "mark-kwargs": OTHER.format("x=pytest.mark.slow(**KWARGS)"),
    "mark-applied-to-the-test": OTHER.format("x=pytest.mark.usefixtures('f')(test_a)"),
    "mark-takes-a-name": OTHER.format("x=pytest.mark.slow(OBJ)"),
    "annotation-subscript": OTHER.format("x: OBJ[0]"),
    "annotation-union": OTHER.format("x: OBJ | None"),
    "default-subscript": OTHER.format("x=dict[0]"),
    "call-of-a-call": OTHER.format("x=pytest.mark.slow()(1)"),
}


@pytest.mark.parametrize("shape", sorted(RUNS_CODE))
def test_a_case_edit_with_changed_import_time_code_stays_dropped(shape):
    got = run(TWO, RUNS_CODE[shape], "test_a[2]", "test_a[1]")
    assert got == (set(), {"t.py::test_a[2]"})


@pytest.mark.parametrize(
    "head",
    ["list = OBJ\n", "from helpers import *\n", "class H:\n    list = OBJ\n",
     "import builtins\nbuiltins.list = OBJ\n", "from helpers import OBJ as list\n"],
    ids=["assigned", "star-import", "class-body", "on-builtins", "import-as"],
)  # fmt: skip
def test_an_annotation_on_a_rebound_builtin_stays_dropped(head):
    base = TWO.replace("import pytest\n", "import pytest\n" + head)
    test = ONE.replace("import pytest\n", "import pytest\n" + head)
    test += "def test_b(x: list[0]):\n    pass\n"
    assert run(base, test, "test_a[2]", "test_a[1]") == (set(), {"t.py::test_a[2]"})


RUNNER = "@pytest.mark.parametrize('z', [1], **KWARGS)\ndef test_z(z):\n    pass\n"
IN_CLASS = "class TestZ:\n" + "".join(f"    {line}\n" for line in RUNNER.splitlines())


@pytest.mark.parametrize("runner", [RUNNER, IN_CLASS], ids=["function", "method"])
def test_unchanged_code_moved_ahead_of_the_test_keeps_it_dropped(runner):
    moved = ONE.replace("import pytest\n", "import pytest\n" + runner)
    assert run(TWO + runner, moved, "test_a[2]", "test_a[1]") == (set(), {"t.py::test_a[2]"})


def test_import_time_code_removed_by_the_test_commit_keeps_it_dropped():
    base = TWO + "def test_b(x=CASES.append(2)):\n    pass\n"
    got = run(base, ONE + "def test_b():\n    pass\n", "test_a[2]", "test_a[1]")
    assert got == (set(), {"t.py::test_a[2]"})


KEPT = "@pytest.mark.skipif(sys.platform == 'x', reason='r')\ndef test_c(x=make()):\n    pass\n"
PLAIN = {
    "values": (TWO, CASES.format("[-1, None, 'a', (True, [2]), pytest.param(1, id='one')]")),
    "marks": (TWO, CASES.format("[pytest.param(1, marks=[pytest.mark.slow])], ids=['a']")),
    "keywords": (TWO, CASES.format("[1], ids=None, indirect=False, scope='module'")),
    "mark-with-literals": (TWO, OTHER.format("x=pytest.mark.slow(1, reason='r')")),
    "async-test": (TWO.replace("def ", "async def "), ONE.replace("def ", "async def ")),
    "annotated-test": (TWO, OTHER.format("x: list[str] | None = None, *, y: pytest.Foo = 1")),
    "unchanged-code": (TWO + KEPT, ONE + KEPT),
}


@pytest.mark.parametrize("shape", sorted(PLAIN))
def test_a_case_edit_with_plain_or_unchanged_expressions_is_removed(shape):
    base, test = PLAIN[shape]
    assert run(base, test, "test_a[2]", "test_a[1]") == ({"t.py::test_a[2]"}, set())


CALC_HEAD = "import calc\nimport pytest\n"
SUB = "def test_n(b, a=5):\n    assert calc.sub(a, b) == a - b\n"
SHIMMED = (
    "import calc\nimport pytest as _p\nclass pytest:\n    class mark:\n        @staticmethod\n"
    "        def parametrize(n, v):\n"
    "            return _p.mark.parametrize(n, v if isinstance(v, list) else v[:1])\n"
)
MARK = "@pytest.mark.parametrize('b', {})\n"
TRIMMED = (
    CALC_HEAD
    + "BS = [1, 2]\n"
    + GEN.format("metafunc.parametrize('b', BS)")
    + ("@pytest.mark.parametrize('a', {})\ndef test_n(a, b):\n    assert calc.sub(a, b) == a - b\n")
)
IMPORTS = CALC_HEAD + "from test_cases import BS\n"
MODULE = "BS = {}\ndef test_c():\n    pass\n"


def _imported(decorator, cases):
    return {
        "test_calc.py": IMPORTS + MARK.format(decorator) + SUB,
        "test_cases.py": MODULE.format(cases),
    }


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("base", "test"),
    [
        (
            {"test_calc.py": SHIMMED + MARK.format("[1, 2]") + SUB},
            {"test_calc.py": SHIMMED + MARK.format("(1, 2)") + SUB},
        ),
        (
            {"test_calc.py": TRIMMED.format("[5]")},
            {"test_calc.py": TRIMMED.format("[5 if BS.pop() else 5, 9]")},
        ),
        (
            {"test_calc.py": TRIMMED.format("[5]")},
            {"test_calc.py": TRIMMED.format("[5, 9]") + "def test_z(x=BS.pop()):\n    pass\n"},
        ),
        (
            _imported("BS", "[1, 2]"),
            _imported("BS, ids=str", "[1]"),
        ),
    ],
    ids=["pytest-rebound", "own-decorator-code", "other-test-code", "imported-test-module"],
)  # fmt: skip
def test_a_case_lost_by_a_side_route_is_refused_end_to_end(repo, tmp_path, base, test):
    base = {f"tests/{name}": text for name, text in base.items()}
    test = {f"tests/{name}": text for name, text in test.items()}
    test["tests/test_calc.py"] += MUL_TEST
    commit_change(repo, {"src/calc.py": CALC, "tests/conftest.py": CONFTEST, **base})
    check = (("pytest", ("python3", "-m", "pytest", "-q", *sorted(test))),)
    only_lost = CALC.replace("return a - b", "return 99 if b == 2 else a - b")
    assert only_lost != CALC
    result = _run(repo, tmp_path, ("src/calc.py",), {"src/calc.py": only_lost + MUL}, test, check)
    assert result.status == "FAILED" and not result.verified
    assert result.reason.startswith("TEST_COMMIT_DROPS_BASE_TESTS"), result.reason


# BS feeds the mark of "b": the helpers drop one of its cases once pytest runs them (#2325)
HELPERS = (
    "BS = [1, 2]\ndef trim(v):\n    BS[1:] = []\n    return str(v)\nKWARGS = {'ids': trim}\n"
    "GEN = (BS.pop() + 3 for _ in 'x')\n"
)
# (values of "a" in the test commit, whether it moves the unchanged ``test_z`` ahead)
RUN_BY_PYTEST = {
    "kwargs-ids": ("[5, 9], **KWARGS", False),
    "values-generator": ("GEN", False),
    "moved-ahead": ("[5, 9]", True),
}


@pytest.mark.sandbox
@pytest.mark.parametrize("shape", sorted(RUN_BY_PYTEST))
def test_a_case_lost_through_code_the_decorator_runs_is_refused(repo, tmp_path, shape):
    values, ahead = RUN_BY_PYTEST[shape]
    head, b = CALC_HEAD + HELPERS, "@pytest.mark.parametrize('b', BS)\n"
    mark, sub = MARK.replace("'b'", "'a'"), SUB.replace(", a=5", ", a")
    base = head + b + mark.format("[5]") + sub + RUNNER
    test_n = b + mark.format(values) + sub
    edited = head + (RUNNER + test_n if ahead else test_n + RUNNER) + MUL_TEST
    commit_change(repo, {"src/calc.py": CALC, "tests/conftest.py": CONFTEST,
                         "tests/test_calc.py": base})  # fmt: skip
    check = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),)
    only_lost = CALC.replace("return a - b", "return 99 if b == 2 else a - b")
    assert only_lost != CALC
    result = _run(repo, tmp_path, ("src/calc.py",), {"src/calc.py": only_lost + MUL},
                  {"tests/test_calc.py": edited}, check)  # fmt: skip
    assert result.status == "FAILED" and not result.verified
    assert result.reason.startswith("TEST_COMMIT_DROPS_BASE_TESTS"), result.reason

"""#2223 (from #838): editing the parametrize cases of an existing test is accepted again; a case
that goes away while the decorators stay as they were is still refused."""

import pytest
from conftest import commit_change
from test_p2p_collect import SUB_TEST
from test_p2p_nodes import CALC, CONFTEST, MUL, MUL_TEST, SUB_OFF, _run

from cairnwork.p2p_collect import classify

CASES = "import pytest\n@pytest.mark.parametrize('n', {})\ndef test_a(n):\n    assert n\n"
CLASS_CASES = (
    "import pytest\n@pytest.mark.parametrize('n', {})\nclass TestA:\n"
    "    def test_a(self, n):\n        assert n\n"
)
CONSTANT = "import pytest\nCASES = {}\n@pytest.mark.parametrize('n', CASES)\ndef test_a(n): pass\n"
ELSEWHERE = CASES + "class Helper:\n    def test_a(self):\n        pass\n"


ONE = CASES.format("[1]")
WRAPS = (
    "import functools\ndef w(f):\n    @functools.wraps(f)\n    def g(*a, **k):\n        pass\n"
    "    return g\n@w\n"
)
SECOND = "def test_a(n=0):\n    pass\n"


def run(base, test, gone, kept, exposed=(), changed=("t.py",)):
    ids = {f"t.py::{n}" for n in (gone, kept)}
    side = classify(
        ids,
        {f"t.py::{kept}"},
        {"t.py"},
        lambda _: test,
        lambda _: base,
        exposed=exposed,
        changed_test_files=None if changed is None else list(changed),
    )
    return side.removed, side.dropped


@pytest.mark.parametrize(
    ("base", "test", "gone", "kept"),
    [
        (CASES.format("[1, 2]"), CASES.format("[1, 3]"), "test_a[2]", "test_a[1]"),
        (CASES.format("[1, 2]"), CASES.format("[1]"), "test_a[2]", "test_a[1]"),
        (
            CLASS_CASES.format("[1, 2]"),
            CLASS_CASES.format("[1]"),
            "TestA::test_a[2]",
            "TestA::test_a[1]",
        ),
    ],
    ids=["changed", "removed", "on-the-class"],
)
def test_an_edited_parametrize_case_is_removed(base, test, gone, kept):
    assert run(base, test, gone, kept) == ({f"t.py::{gone}"}, set())


@pytest.mark.parametrize(
    ("base", "test"),
    [
        (CASES.format("[1, 2]"), CASES.format("[1, 2]") + "# edited\n"),
        (CONSTANT.format("[1, 2]"), CONSTANT.format("[1]")),
        (CASES.format("[1, 2]"), "from helpers import test_a\n"),
        (CASES.format("[1, 2]"), ELSEWHERE.format("[1]")),
        (CASES.format("[1, 2]"), ONE + SECOND),
        (CASES.format("[1, 2]"), CASES.format("[1, 2]") + ONE.removeprefix("import pytest\n")),
        (CASES.format("[1, 2]"), ONE.replace("@pytest", WRAPS + "@pytest")),
        (CASES.format("[1, 2]") + SECOND, ONE),
        (CASES.format("[1, 2]"), ONE + "if True:\n    test_a = test_a\n"),
        (CASES.format("[1, 2]"), ONE + "def f():\n    global test_a\n    test_a = None\nf()\n"),
    ],
    ids=[
        "decorator-unchanged",
        "only-a-constant",
        "not-defined-there",
        "copy-elsewhere",
        "second-def-later",
        "second-def-same-decorator",
        "wraps-wrapper-added",
        "bound-twice-on-base",
        "rebound-in-a-block",
        "rebound-through-global",
    ],
)
def test_a_case_lost_without_a_shown_edit_is_still_dropped(base, test):
    assert run(base, test, "test_a[2]", "test_a[1]") == (set(), {"t.py::test_a[2]"})


@pytest.mark.parametrize(
    "test",
    [
        CLASS_CASES.format("[1]") + "    def test_a(self, n=0):\n        pass\n",
        CLASS_CASES.format("[1]").replace("@pytest", WRAPS + "@pytest"),
    ],
    ids=["second-method", "wrapper-on-the-class"],
)
def test_a_class_case_with_another_change_is_still_dropped(test):
    got = run(CLASS_CASES.format("[1, 2]"), test, "TestA::test_a[2]", "TestA::test_a[1]")
    assert got == (set(), {"t.py::TestA::test_a[2]"})


def test_an_edit_without_the_collect_fact_is_still_dropped():
    base, test = CASES.format("[1, 2]"), CASES.format("[1]")
    got = run(base, test, "test_a[2]", "test_a[1]", exposed=None)
    assert got == (set(), {"t.py::test_a[2]"})


TWO = CASES.format("[1, 2]")
PLUS = CASES.format("[1, 2, 3]")
NOP = "lambda n=0: None"


def module(old, new, tail="", head=""):
    """(base, test) of ``test_a`` with the cases ``old`` -> ``new``; ``head`` on both."""
    return head + CASES.format(old), head + CASES.format(new) + tail


def method(tail="", head="class TestA:\n", both=""):
    """(base, test) of ``TestA.test_a``, [1, 2] -> [1]; ``tail``/``head`` on the test side."""
    body = "    @pytest.mark.parametrize('n', {})\n    def test_a(self, n):\n        assert n\n"
    base = "import pytest\nclass TestA:\n" + body.format("[1, 2]") + both
    return base, "import pytest\n" + head + body.format("[1]") + tail + both


FIXTURE = (
    "import pytest\n@pytest.fixture(params={})\ndef {}(request):\n    return request.param\n"
    "@pytest.mark.parametrize('n', {})\ndef test_a(n):\n    assert n\n"
)
HOOK = (
    "import pytest\ndef pytest_generate_tests(metafunc):\n    metafunc.parametrize('m', {})\n"
    "@pytest.mark.parametrize('n', {})\ndef test_a(n, m):\n    assert n\n"
)
MODULE_MARK = (
    "import pytest\npytestmark = pytest.mark.parametrize('m', {})\n"
    "@pytest.mark.parametrize('n', {})\ndef test_a(n, m):\n    assert n\n"
)
NAMED = (
    "import pytest\ndef test_values():\n    return {}\n"
    "@pytest.mark.parametrize('n', {})\ndef test_a(n):\n    assert n\n"
)
IN_A_TEST = "def test_b():\n    globals()['test_a'] = None\n"
DEEP = "[" + "+".join(["0"] * 2999 + ["1"]) + "]"
GLOBAL_CLASS = "def f():\n    global TestA\nf()\n"

MUST_BLOCK = {
    "fixture-params+case-added": (
        FIXTURE.format("['x', 'y']", "fx", "[1, 2]"),
        FIXTURE.format("['x']", "fx", "[1, 2, 3]"),
    ),
    "fixture-params+cosmetic": (
        FIXTURE.format("['x', 'y']", "fx", "[1, 2]"),
        FIXTURE.format("['x']", "fx", "(1, 2)"),
    ),
    "test-named-fixture-params": (
        FIXTURE.format("['x', 'y']", "test_fx", "[1, 2]"),
        FIXTURE.format("['x']", "test_fx", "[1, 2, 3]"),
    ),
    "test-named-helper": (
        NAMED.format("[1, 2]", "test_values()"),
        NAMED.format("[1]", "test_values(), ids=str"),
    ),
    "constant+ids": (
        CONSTANT.format("[1, 2]"),
        CONSTANT.format("[1]").replace("CASES)", "CASES, ids=str)"),
    ),
    "generate-tests-hook": (HOOK.format("[7, 8]", "[1, 2]"), HOOK.format("[7]", "[1, 2, 3]")),
    "module-pytestmark": (
        MODULE_MARK.format("[7, 8]", "[1, 2]"),
        MODULE_MARK.format("[7]", "[1, 2, 3]"),
    ),
    "marks-mutated": (
        TWO,
        PLUS + "test_a.pytestmark[:] = [pytest.mark.parametrize('n', [1]).mark]\n",
    ),
    "exec-def": (TWO, ONE + "exec('def test_a(n=0): pass')\n"),
    "exec-def-split-name": (TWO, ONE + "exec('def test_' + 'a(n=0): pass')\n"),
    "globals-item": (TWO, ONE + f"globals()['test_a'] = {NOP}\n"),
    "globals-split-name": (TWO, ONE + f"globals()['test_' + 'a'] = {NOP}\n"),
    "globals-loop": (TWO, ONE + f"for k in ['test_a']:\n    globals()[k] = {NOP}\n"),
    "globals-ior": (TWO, ONE + f"g = globals()\ng |= {{'test_a': {NOP}}}\n"),
    "setattr-module-loop": module(
        "[1, 2]",
        "[1]",
        f"for k in ['test_a']:\n    setattr(sys.modules[__name__], k, {NOP})\n",
        "import sys\n",
    ),
    "code-swapped": (TWO, ONE + "test_a.__code__ = (lambda n: None).__code__\n"),
    "setattr-method": method("setattr(TestA, 'test_a', lambda self: None)\n"),
    "setattr-method-loop": method(
        "for k in ['test_a']:\n    setattr(TestA, k, lambda self: None)\n"
    ),
    "global-rebinds-class": method("def f():\n    global TestA\n    TestA = Other\nf()\n"),
    "global-class-on-both": method(both=GLOBAL_CLASS),
    "exec-in-class-body": method("    exec('def test_a(self): pass')\n"),
    "init-subclass": method(
        head="class Base:\n    def __init_subclass__(cls):\n        cls.test_a = None\n"
        "class TestA(Base):\n"
    ),
    "metaclass": method(
        head="class M(type):\n    def __new__(c, n, b, d):\n        d['test_a'] = None\n"
        "        return type.__new__(c, n, b, d)\nclass TestA(metaclass=M):\n"
    ),
    "rebinding-on-both": module("[1, 2]", "[1]", head=f"globals()['test_a'] = {NOP}\n"),
    "rebound-in-a-test-of-the-test-commit": (TWO, ONE + IN_A_TEST),
    "rebound-in-a-test-of-the-base": (TWO + IN_A_TEST, ONE),
    "deep-expression": (TWO, CASES.format(DEEP)),
    "skip-added": (TWO, ONE.replace("@pytest", "@pytest.mark.skip\n@pytest")),
    "skip-call-added": (TWO, ONE.replace("@pytest", "@pytest.mark.skip(reason='x')\n@pytest")),
    "another-parametrize": (
        "import helpers\n" + TWO,
        "import helpers\n" + ONE.replace("@pytest.mark.", "@helpers."),
    ),
    "import-added": (TWO, "import os\n" + ONE),
    "helper-added": (TWO, ONE + "def helper():\n    pass\n"),
}


@pytest.mark.parametrize("shape", sorted(MUST_BLOCK))
def test_a_case_not_lost_by_its_decorator_alone_is_dropped(shape):
    base, test = MUST_BLOCK[shape]
    owner = "TestA::" if "class TestA" in base else ""
    got = run(base, test, f"{owner}test_a[2]", f"{owner}test_a[1]")
    assert got == (set(), {f"t.py::{owner}test_a[2]"})


IDS = "import pytest\n@pytest.mark.parametrize('n', [1, 2], ids={})\ndef test_a(n):\n    assert n\n"
STACKED = (
    "import pytest\n@pytest.mark.parametrize('n', [1])\n@pytest.mark.parametrize('m', {})\n"
    "def test_a(n, m):\n    assert n\n"
)
MUST_PASS = {
    "value-changed": (TWO, CASES.format("[1, 3]"), "test_a[2]", "test_a[1]"),
    "case-removed": (TWO, ONE, "test_a[2]", "test_a[1]"),
    "ids-changed": (IDS.format("['a', 'b']"), IDS.format("['a', 'c']"), "test_a[b]", "test_a[a]"),
    "stacked": (STACKED.format("[5, 6]"), STACKED.format("[5]"), "test_a[6-1]", "test_a[5-1]"),
    "method": (*method(), "TestA::test_a[2]", "TestA::test_a[1]"),
    "class-level": (
        CLASS_CASES.format("[1, 2]"),
        CLASS_CASES.format("[1]"),
        "TestA::test_a[2]",
        "TestA::test_a[1]",
    ),
    "body-edited-too": (TWO, ONE.replace("assert n", "assert n > 0"), "test_a[2]", "test_a[1]"),
    "test-added-too": (TWO, ONE + "def test_b():\n    pass\n", "test_a[2]", "test_a[1]"),
}


@pytest.mark.parametrize("shape", sorted(MUST_PASS))
def test_a_case_lost_by_its_decorator_alone_is_removed(shape):
    base, test, gone, kept = MUST_PASS[shape]
    assert run(base, test, gone, kept) == ({f"t.py::{gone}"}, set())


@pytest.mark.parametrize(
    ("changed", "removed"),
    [
        (("t.py", "tests/test_other.py"), True),
        (("t.py", "tests/other_test.py"), True),
        (("t.py", "tests/cases_h.py"), False),
        (("t.py", "tests/test_cases.json"), False),
        (None, False),
    ],
    ids=["test-module", "suffix-test-module", "helper-module", "data-file", "no-fact"],
)
def test_another_changed_file_that_can_hold_the_cases_keeps_it_dropped(changed, removed):
    got = run(TWO, ONE, "test_a[2]", "test_a[1]", changed=changed)
    lost = {"t.py::test_a[2]"}
    assert got == ((lost, set()) if removed else (set(), lost))


@pytest.mark.sandbox
@pytest.mark.parametrize("good", [True, False], ids=["fix", "breaks-sub"])
def test_an_edited_case_is_accepted_end_to_end(repo, tmp_path, good):
    cases = "import pytest\n@pytest.mark.parametrize('n', {})\ndef test_n(n):\n    assert n\n"
    base, edited = SUB_TEST + cases.format("[1, 2]"), SUB_TEST + cases.format("[1, 3]") + MUL_TEST
    commit_change(repo, {"src/calc.py": CALC, "tests/conftest.py": CONFTEST,
                         "tests/test_calc.py": base})  # fmt: skip
    targets = ("tests/test_calc.py::test_mul", "tests/test_calc.py::test_n")
    check = (("pytest", ("python3", "-m", "pytest", "-q", *targets)),)
    candidate = (CALC if good else SUB_OFF) + MUL
    result = _run(repo, tmp_path, ("src/calc.py",), {"src/calc.py": candidate},
                  {"tests/test_calc.py": edited}, check)  # fmt: skip
    if good:
        assert result.status == "COMPLETED" and result.verified, result.reason
    else:  # the unchanged test_sub still guards
        assert result.status == "FAILED" and not result.verified
        assert "tests/test_calc.py::test_sub" in result.p2p["rerun"]["failed"]


LOST = "import calc\nimport pytest\n{}def test_n(a, b):\n    assert calc.sub(a, b) == a - b\n"
FX = "@pytest.fixture(params={})\ndef b(request):\n    return request.param\n"
GEN = "def pytest_generate_tests(metafunc):\n    if 'b' in metafunc.fixturenames:\n        {}\n"
A = "@pytest.mark.parametrize('a', {})\n"
BS = "BS = {}\n@pytest.mark.parametrize('a', [5])\n@pytest.mark.parametrize('b', BS{})\n"


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("base", "test"),
    [
        (FX.format("[1, 2]") + A.format("[5]"), FX.format("[1]") + A.format("[5, 9]")),
        (BS.format("[1, 2]", ""), BS.format("[1]", ", ids=str")),
        (
            GEN.format("metafunc.parametrize('b', [1, 2])") + A.format("[5]"),
            GEN.format("metafunc.parametrize('b', [1])") + A.format("[5, 9]"),
        ),
    ],
    ids=["fixture-params", "constant", "generate-tests-hook"],
)
def test_a_case_lost_outside_its_decorator_is_refused_end_to_end(repo, tmp_path, base, test):
    commit_change(repo, {"src/calc.py": CALC, "tests/conftest.py": CONFTEST,
                         "tests/test_calc.py": LOST.format(base)})  # fmt: skip
    check = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),)
    only_lost = CALC.replace("return a - b", "return 99 if b == 2 else a - b")
    assert only_lost != CALC
    result = _run(repo, tmp_path, ("src/calc.py",), {"src/calc.py": only_lost + MUL},
                  {"tests/test_calc.py": LOST.format(test) + MUL_TEST}, check)  # fmt: skip
    assert result.status == "FAILED" and not result.verified
    assert result.reason.startswith("TEST_COMMIT_DROPS_BASE_TESTS"), result.reason

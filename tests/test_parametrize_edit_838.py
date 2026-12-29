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


def run(base, test, gone, kept, exposed=()):
    ids = {f"t.py::{n}" for n in (gone, kept)}
    side = classify(
        ids, {f"t.py::{kept}"}, {"t.py"}, lambda _: test, lambda _: base, exposed=exposed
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

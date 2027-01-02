"""#2330: a test class whose base is imported does not take the ``__init__`` of an earlier class
in the file. If pytest does not collect it, a later step still refuses it."""

import ast

import pytest
from conftest import commit_change
from test_deferred_collection import FIX, INIT, METHOD, _argv
from test_deferred_tests import REGRESSION, SeeingWorker, make_test_commit, run

from cairnwork.deferred_nodes import test_functions as derive

T = "tests/test_regression.py"
HELPER = "class Helper:\n" + INIT


def _uncollected(prefix: str, base: str) -> bool:
    source = f"{prefix}{HELPER}class TestK({base}):\n    def test_m(self):\n        pass\n"
    return "TestK" in derive(ast.parse(source))[1]


@pytest.mark.parametrize(
    ("prefix", "base"),
    [
        ("from lib import Base\n", "Base"),
        ("from lib import Other as Base\n", "Base"),
    ],
)
def test_an_outside_base_takes_no_flag(prefix: str, base: str) -> None:
    assert not _uncollected(prefix, base)


@pytest.mark.parametrize(
    ("prefix", "base"),
    [
        ("", "Helper"),
        ("", "Unknown"),
        ("", "Exception"),  # a builtin keeps it: such a class is not collected either way
        ("from t import exec as g\n", "object"),  # not the plain ``object`` of #2215
        ("from lib import *\n", "Base"),
        ("from lib import Base\nBase = make()\n", "Base"),
        ("Exception = make()\n", "Exception"),
        ("if X:\n    from lib import Exception\n", "Exception"),
        ("from lib import Base\n", "Base, Helper"),
    ],
)
def test_a_base_that_may_be_an_earlier_class_keeps_the_flag(prefix: str, base: str) -> None:
    assert _uncollected(prefix, base)


PLAIN = "class Base:\n    pass\n"
WITH_INIT = "class Base:\n" + INIT
# without __init__ on the base commit, where add is wrong; with one on the candidate
LATER_INIT = "from calc import add\nclass Base:\n    if add(1, 1) == 2:\n" + INIT.replace(
    "    ", "        ", 1
).replace("\n        self", "\n            self")


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("lib", "base_name", "reason"),
    [
        (PLAIN, "Base", ""),
        (WITH_INIT, "Base", "DEFERRED_TESTS_NOT_RUN:"),
        (PLAIN, "Exception", "DEFERRED_TESTS_NOT_COLLECTED:"),
        (LATER_INIT, "Base", "DEFERRED_TESTS_NOT_RUN_IN_VERIFICATION:"),
    ],
    ids=["collected", "imported-init", "builtin-init", "init-on-candidate"],
)
def test_a_class_pytest_does_not_collect_is_refused_later(
    project, tmp_path, lib, base_name, reason
) -> None:
    commit_change(project, {"tests/lib_2330.py": lib})
    body = f"from lib_2330 import Base\n{REGRESSION}{HELPER}class TestK({base_name}):\n{METHOD}"
    base, test_commit = make_test_commit(project, {T: body})
    worker = SeeingWorker({"src/calc.py": FIX})
    result = run(project, tmp_path, base, test_commit, worker, verifiers=_argv(T))
    assert result.verified is (not reason), result.reason
    assert result.reason.startswith(reason or "CORE_VERIFIED"), result.reason


# a TestCase class, a helper with ``__init__`` and an exception class: pytest never collects the
# last one, so its inherited ids must not turn a change beside them into required tests
BESIDE = (
    "import unittest\nimport pytest\nfrom calc import add\n"
    "class TestSum(unittest.TestCase):\n    def test_zero(self):\n        pass\n"
    f"{HELPER}"
)
CONSTANT = "LIMIT = 2\n"
FIXTURE = "@pytest.fixture\ndef limit():\n    return 2\n"


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("error", "added"),
    [("MyError", CONSTANT), ("MyError", FIXTURE), ("TestError", CONSTANT)],
    ids=["constant", "fixture", "test-named"],
)
def test_a_change_beside_an_exception_class_is_still_verified(
    project, tmp_path, error, added
) -> None:
    body = f"{BESIDE}class {error}(Exception):\n    pass\n"
    commit_change(project, {T: body})
    base, test_commit = make_test_commit(project, {T: body + added + REGRESSION})
    worker = SeeingWorker({"src/calc.py": FIX})
    result = run(project, tmp_path, base, test_commit, worker, verifiers=_argv(T))
    assert result.verified, result.reason


# a mixin on an imported base: pytest does not collect it by name, and main leaves the file's
# module-level code out of its ids once an earlier class has ``__init__``; so a change beside it
# must not turn its inherited ids into required tests
MIXIN = "from lib_2330 import Base\n" + BESIDE + "class ProducerTestsMixin(Base):\n" + METHOD
USED = MIXIN + "class TestReal(ProducerTestsMixin):\n    n = 1\n"
AUTOUSE = FIXTURE.replace("@pytest.fixture", "@pytest.fixture(autouse=True)")


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("body", "added"),
    [
        (MIXIN, CONSTANT),
        (MIXIN, FIXTURE),
        (MIXIN, AUTOUSE),
        (MIXIN, "class Cfg:\n    pass\n"),
        (USED, CONSTANT),
    ],
    ids=["constant", "fixture", "autouse", "plain-class", "used-mixin"],
)
def test_a_change_beside_a_mixin_on_an_imported_base_is_still_verified(
    project, tmp_path, body, added
) -> None:
    commit_change(project, {"tests/lib_2330.py": PLAIN, T: body})
    base, test_commit = make_test_commit(project, {T: body + added + REGRESSION})
    worker = SeeingWorker({"src/calc.py": FIX})
    result = run(project, tmp_path, base, test_commit, worker, verifiers=_argv(T))
    assert result.verified, result.reason


@pytest.mark.sandbox
def test_a_constant_does_not_make_an_old_test_on_an_imported_base_required(
    project, tmp_path
) -> None:
    body = f"from lib_2330 import Base\nfrom calc import add\n{HELPER}class TestK(Base):\n{METHOD}"
    commit_change(project, {"tests/lib_2330.py": PLAIN, T: body})
    base, test_commit = make_test_commit(project, {T: body + CONSTANT})
    worker = SeeingWorker({"src/calc.py": FIX})
    result = run(project, tmp_path, base, test_commit, worker, verifiers=_argv(T))
    assert not result.verified
    assert result.reason.startswith("TESTS_DO_NOT_FAIL_ON_BASE"), result.reason

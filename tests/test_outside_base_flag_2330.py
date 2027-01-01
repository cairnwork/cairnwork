"""#2330: a test class whose base is imported or a builtin does not take the ``__init__`` of an
earlier class in the file. If pytest does not collect it, a later step still refuses it."""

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
        ("", "Exception"),
        ("from t import exec as g\n", "object"),  # not the plain ``object`` of #2215
    ],
)
def test_an_outside_base_takes_no_flag(prefix: str, base: str) -> None:
    assert not _uncollected(prefix, base)


@pytest.mark.parametrize(
    ("prefix", "base"),
    [
        ("", "Helper"),
        ("", "Unknown"),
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
        (PLAIN, "Exception", "DEFERRED_TESTS_NOT_RUN:"),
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

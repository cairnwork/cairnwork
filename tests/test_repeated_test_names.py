"""A test name defined twice in one scope: a change to the replaced definition is refused."""

from __future__ import annotations

import ast
import sys

import pytest
from test_hidden_deferred_tests import REGRESSION, _new_tests

from cairnwork.deferred_overlay import TestCommitRejected, author_reason
from cairnwork.deferred_repeated import refuse_repeated, repeated

F = "tests/test_x.py"
ONE = "assert 1"
NEW = "assert 2"

FUNC = "def test_a():\n    {}\ndef test_a():\n    pass\n"
ASYNC = "async def test_a():\n    {}\ndef test_a():\n    pass\n"
METHOD = "class TestA:\n    def test_a(self):\n        {}\n    def test_a(self):\n        pass\n"
CLASS = (
    "class TestA:\n    def test_a(self):\n        {}\n"
    "class TestA:\n    def test_b(self):\n        pass\n"
)
CASE = (
    "import unittest\nclass Flow(unittest.TestCase):\n    def test_a(self):\n        {}\n"
    "class Flow(unittest.TestCase):\n    def test_b(self):\n        pass\n"
)
CASE_BY_BASE = (
    "from unittest import TestCase\nclass Root(TestCase):\n    pass\n"
    "class Flow(Root):\n    def test_a(self):\n        {}\n"
    "class Flow(Root):\n    def test_b(self):\n        pass\n"
)
NESTED = (
    "class TestO:\n    class TestA:\n        def test_a(self):\n            {}\n"
    "    class TestA:\n        pass\n"
)
MIXIN = (
    "class Shared:\n    def test_a(self):\n        {}\n    def test_a(self):\n        pass\n"
    "class TestA(Shared):\n    pass\n"
)
INHERITED = (
    "class Shared:\n    def test_a(self):\n        {}\n"
    "class TestA(Shared):\n    pass\nclass TestA:\n    pass\n"
)
BY_A_CLASS = "class TestA:\n    def test_a(self):\n        {}\ndef TestA():\n    pass\n"
APART = "def test_a():\n    {}\ndef helper():\n    pass\nX = 1\ndef test_a():\n    pass\n"

REFUSED = {
    "function": (FUNC, "test_a"),
    "async": (ASYNC, "test_a"),
    "method": (METHOD, "TestA.test_a"),
    "class": (CLASS, "TestA"),
    "testcase": (CASE, "Flow"),
    "testcase-by-base": (CASE_BY_BASE, "Flow"),
    "nested-class": (NESTED, "TestO.TestA"),
    "mixin-method": (MIXIN, "Shared.test_a"),
    "inherited": (INHERITED, "TestA"),
    "class-by-def": (BY_A_CLASS, "TestA"),
    "apart": (APART, "test_a"),
}


def _refuse(new: str, old: str = "") -> None:
    refuse_repeated(F, ast.parse(new), ast.parse(old))


@pytest.mark.parametrize("shape", sorted(REFUSED))
@pytest.mark.parametrize("old", ["changed", "added"])
def test_a_replaced_test_that_changes_is_refused_by_name(shape, old):
    text, name = REFUSED[shape]
    with pytest.raises(TestCommitRejected) as err:
        _refuse(text.format(NEW), text.format(ONE) if old == "changed" else "")
    assert err.value.code == "DEFERRED_TESTS_UNREADABLE"
    assert f"{F}: defined more than once in the same scope: {name};" in str(err.value)


@pytest.mark.parametrize("shape", sorted(REFUSED))
def test_an_unchanged_repeat_does_not_block_a_new_test(shape):
    text = REFUSED[shape][0].format(ONE)
    _refuse(text + "def test_new():\n    assert 0\n", "# moved\n\n" + text)


def test_a_base_test_that_a_new_definition_replaces_is_left_to_p2p():
    """It is no new test; P2P names the loss (TEST_COMMIT_DROPS_BASE_TESTS, #1127)."""
    old = "def test_a():\n    assert 1\n"
    _refuse(old + "def test_a():\n    assert 2\n", old)
    with pytest.raises(TestCommitRejected):  # changed as well as replaced
        _refuse("def test_a():\n    assert 3\ndef test_a():\n    assert 2\n", old)


PASSES = {
    "last-changes": (FUNC.format(ONE).replace("pass", NEW), FUNC.format(ONE)),
    "renamed-apart": ("def test_b():\n    assert 1\ndef test_a():\n    pass\n", FUNC.format(ONE)),
    "removed": ("def test_a():\n    pass\n", FUNC.format(ONE)),
    "other-scope": (
        "class TestA:\n    def test_a(self):\n        assert 2\n"
        "class TestB:\n    def test_a(self):\n        pass\ndef test_a():\n    pass\n",
        "",
    ),
    "helpers": ("def make():\n    return 1\ndef make():\n    return 2\n", ""),
    "helper-class": ("class Box:\n    x = 1\nclass Box:\n    x = 2\n", ""),
    "property": (
        "class Box:\n    @property\n    def test_mode(self):\n        return 1\n"
        "    @test_mode.setter\n    def test_mode(self, value):\n        pass\n",
        "",
    ),
}


@pytest.mark.parametrize("shape", sorted(PASSES))
def test_what_still_runs_is_not_refused(shape):
    _refuse(*PASSES[shape])


@pytest.mark.parametrize("decorator", ["other.setter", "test_a.mark"])
def test_another_decorator_still_replaces(decorator):
    text = (
        "class TestA:\n    def test_a(self):\n        assert 2\n"
        f"    @{decorator}\n    def test_a(self, value):\n        pass\n"
    )
    assert [name for name, _ in repeated(ast.parse(text))] == ["TestA.test_a"]


def test_a_class_is_no_accessor():
    text = "class TestA:\n    x = 1\n@TestA.setter\nclass TestA:\n    x = 2\n"
    assert [name for name, _ in repeated(ast.parse(text))] == ["TestA"]


def test_a_nested_class_knows_an_outer_base():
    text = (
        "class Root(TestCase):\n    pass\nclass TestO:\n"
        "    class Flow(Root):\n        x = 1\n    class Flow(Root):\n        x = 2\n"
    )
    assert [name for name, _ in repeated(ast.parse(text))] == ["TestO.Flow"]


PROPERTY = "    @property\n    def test_a(self):\n        {}\n"
SETTER = "    @{}.setter\n    def test_a(self, value):\n        pass\n"
KEEP = "def keep(fn):\n    fn.setter = lambda g: g\n    return fn\n"
OVERLOAD = (
    "@{0}\ndef test_a(x: int = 1) -> None: ...\n@{0}\ndef test_a(x: str = '') -> None: ...\n"
    "def test_a(x=1):\n    pass\n"
)
FIXTURE = "@{0}\ndef test_a():\n    {{}}\n@{0}\ndef test_a():\n    pass\n"
NO_TEST_LOST = {
    "property-chain": "class Box:\n" + PROPERTY + SETTER.format("test_a") + SETTER.format("test_a"),
    "overload": "from typing import overload\n" + OVERLOAD.format("overload"),
    "overload-dotted": "import typing\n" + OVERLOAD.format("typing.overload"),
    "fixture-imported": "from pytest import fixture\n" + FIXTURE.format("fixture()"),
    "property-in-a-plain-subclass": "class P(object):\n    x = 1\nclass Q(P):\n"
    + PROPERTY
    + SETTER.format("test_a") * 2,
    "property-beside-a-setattr": "def put(o, n, v):\n    setattr(o, n, v)\n    o.test_a = v\n"
    "class Box:\n" + PROPERTY + SETTER.format("test_a") * 2,
    "fixture-beside-a-spelled-setattr": "import pytest\ndef put(mp, o):\n"
    "    mp.setattr(o, 'x', 1)\n    mp.setattr('os.sep', '/')\n" + FIXTURE.format("pytest.fixture"),
    "overload-extensions": "import typing_extensions\n"
    + OVERLOAD.format("typing_extensions.overload"),
    "fixture": "import pytest\n" + FIXTURE.format("pytest.fixture"),
    "fixture-called": "import pytest\n" + FIXTURE.format("pytest.fixture(name='a')"),
}


@pytest.mark.parametrize("shape", sorted(NO_TEST_LOST))
def test_what_pytest_never_collects_is_no_lost_test(shape):
    _refuse(NO_TEST_LOST[shape].replace("{}", NEW), NO_TEST_LOST[shape].replace("{}", ONE))
    _refuse(NO_TEST_LOST[shape].replace("{}", NEW))


METHOD_A = "    def test_a(self):\n        assert 2\n"
META = "class M(type):\n    pass\n"
REPEAT = METHOD_A * 2
UNSURE = {
    "module-from-elsewhere": "import pytest as other\nfrom helpers import pytest\n"
    + FIXTURE.format("pytest.fixture"),
    "word-from-elsewhere": "from pytest import fixture as other\nfrom helpers import fixture\n"
    + FIXTURE.format("fixture"),
    "accessor-of-another-name": "class TestA:\n" + PROPERTY + SETTER.format("other") * 2,
    "match-as-between": "class TestA:\n"
    + PROPERTY
    + "    match reg:\n        case test_a:\n            pass\n"
    + SETTER.format("test_a") * 2,
    "match-star-between": "class TestA:\n"
    + PROPERTY
    + "    match reg:\n        case [*test_a]:\n            pass\n"
    + SETTER.format("test_a") * 2,
    "renamed-fixture": "from pytest import fixture as made\n" + FIXTURE.format("made"),
    "renamed-module": "import typing as t\n" + OVERLOAD.format("t.overload"),
    "relative-import": "from .pytest import fixture\n" + FIXTURE.format("fixture"),
    "import-in-a-block": "if 1:\n    import pytest\n" + FIXTURE.format("pytest.fixture"),
    "another-word-of-pytest": "import pytest\n" + FIXTURE.format("pytest.overload"),
    "under-another-root": "import pytest\n" + FIXTURE.format("reg.pytest.fixture"),
    "fixture-beside-an-unspelled-setattr": "import pytest\nsetattr(pytest, name, keep)\n"
    + FIXTURE.format("pytest.fixture"),
    "fixture-beside-setattr-by-another-name": "import pytest\nput = setattr\n"
    + FIXTURE.format("pytest.fixture"),
    "fixture-named-in-a-string": "import pytest\nsetattr(pytest, 'fixture', keep)\n"
    + FIXTURE.format("pytest.fixture"),
    "fixture-named-in-an-argument": "import pytest\nswap(pytest, fixture=keep)\n"
    + FIXTURE.format("pytest.fixture"),
    "metaclass": META + "class TestA(metaclass=M):\n" + PROPERTY * 2,
    "metaclass-of-a-base": META
    + "class B(metaclass=M):\n    pass\nclass TestA(B):\n"
    + PROPERTY * 2,
    "fixture-under-a-metaclass": "import pytest\n"
    + META
    + "class TestA(metaclass=M):\n    @pytest.fixture\n"
    + "    @pytest.fixture\n".join([METHOD_A] * 2),
    "base-not-read": "class TestA(Base[int]):\n" + PROPERTY * 2,
    "base-imported": "from helpers import Base\nclass TestA(Base):\n" + PROPERTY * 2,
    "base-bound-twice": "class B:\n    pass\ndef put():\n    global B\nclass TestA(B):\n"
    + PROPERTY * 2,
    "base-later": "class TestA(B):\n" + PROPERTY * 2 + "class B:\n    pass\n",
    "own-object": "class object(metaclass=M):\n    pass\nclass TestA(object):\n" + PROPERTY * 2,
    "class-under-a-decorator": "@swap\nclass TestA:\n" + PROPERTY * 2,
    "accessor-of-another-class": "class P:\n"
    + PROPERTY
    + "class Q:\n"
    + SETTER.format("P.test_a") * 2,
    "match-between": "class TestA:\n"
    + PROPERTY
    + "    match reg:\n        case {{**test_a}}:\n            pass\n"
    + SETTER.format("test_a") * 2,
    "accessor-of-a-function": KEEP
    + "class TestA:\n    @keep\n"
    + METHOD_A
    + SETTER.format("test_a"),
    "accessor-of-another-object": "class TestA:\n" + METHOD_A + SETTER.format("reg.test_a"),
    "test-before-a-property": "class TestA:\n" + METHOD_A + PROPERTY + SETTER.format("test_a"),
    "own-property": "def property(fn):\n    return fn\nclass TestA:\n" + PROPERTY * 2,
    "imported-property": "from helpers import property\nclass TestA:\n" + PROPERTY * 2,
    "star": "from helpers import *\nclass TestA:\n" + PROPERTY * 2,
    "namespace": "globals().update(x=1)\nclass TestA:\n" + PROPERTY * 2,
    "property-under-another": "class TestA:\n" + PROPERTY.replace("@", "@keep\n    @") * 2,
    "own-fixture": "def fixture(fn):\n    return fn\n" + FIXTURE.format("fixture"),
    "fixture-not-imported": FIXTURE.format("pytest.fixture"),
    "fixture-written": "import pytest\npytest.fixture = keep\n" + FIXTURE.format("pytest.fixture"),
    "fixture-of-another": "from helpers import fixture\n" + FIXTURE.format("fixture"),
    "fixture-two-origins": "from pytest import fixture\nfrom zoo import fixture\n"
    + FIXTURE.format("fixture"),
    "class-rebound": "class P:\n"
    + PROPERTY
    + "P = reg\nclass TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "class-in-a-block": "class P:\n"
    + PROPERTY
    + "if 1:\n    class P:\n        test_a = reg\nclass TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "class-decorated": "@swap\nclass P:\n"
    + PROPERTY
    + "class TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "property-replaced": "class P:\n"
    + PROPERTY
    + METHOD_A
    + "class TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "fixture-imported-and-own": "from pytest import fixture\ndef fixture(fn):\n    return fn\n"
    + FIXTURE.format("fixture"),
    "class-imported": "class P:\n"
    + PROPERTY
    + "from helpers import P\nclass TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "class-now-a-function": "class P:\n"
    + PROPERTY
    + "def P():\n    pass\nclass TestA:\n"
    + SETTER.format("P.test_a") * 2,
    "class-now-the-name": "class TestA:\n"
    + PROPERTY
    + "    class test_a:\n        pass\n"
    + SETTER.format("test_a") * 2,
    "name-in-a-block-between": "class TestA:\n"
    + PROPERTY
    + "    if 1:\n        @keep\n        def test_a(self):\n            pass\n"
    + SETTER.format("test_a") * 2,
    "accessor-of-nothing-known": "class TestA:\n" + SETTER.format("other") * 2,
    "no-accessor": "class TestA:\n"
    + PROPERTY
    + SETTER.format("test_a").replace("setter", "fget") * 2,
    "name-rebound-between": "class TestA:\n"
    + PROPERTY
    + "    test_a = reg\n"
    + SETTER.format("test_a") * 2,
}


@pytest.mark.parametrize("shape", sorted(UNSURE))
def test_a_decorator_that_is_not_surely_the_known_one_makes_a_test(shape):
    with pytest.raises(TestCommitRejected):
        _refuse(UNSURE[shape].replace("{}", NEW).replace("{{", "{").replace("}}", "}"))


@pytest.mark.skipif(sys.version_info < (3, 12), reason="syntax of Python 3.12")
def test_a_class_with_type_parameters_is_not_plain():
    with pytest.raises(TestCommitRejected):
        _refuse("class TestA[property]:\n" + PROPERTY.replace("{}", NEW) * 2)


DEEP = {
    "elif": "def deep(q):\n    if q == 0: return 0\n"
    + "".join(f"    elif q == {i}: return {i}\n" for i in range(1, 400)),
    "sum": "def deep():\n    return " + " + ".join(["1"] * 1500) + "\n",
}


@pytest.mark.parametrize("shape", sorted(DEEP))
def test_a_deep_helper_is_never_dumped(shape):
    repeat = FUNC.format(ONE)
    _refuse(DEEP[shape] + repeat + "def test_new():\n    assert 0\n", DEEP[shape] + repeat)


BASE = "class Base:\n    def helper(self):\n        return {}\n    def test_i(self):\n        {}\n"
PAIR = "class TestC(Base):\n" + METHOD_A + "class TestC({}):\n" + METHOD_A


@pytest.mark.parametrize("last", ["Base", "object"])
@pytest.mark.parametrize("first", ["Base", "Base[int]", "mixed.Base", "Alias", "Middle"])
def test_a_base_test_that_changes_counts_for_a_replaced_class(first, last):
    """Which class runs it is not worked out: the change is refused, run elsewhere or not."""
    between = "Alias = Base\nclass Middle(Alias):\n    pass\n"
    pair = between + PAIR.replace("(Base)", f"({first})").format(last)
    old = BASE.format(1, ONE) + pair
    _refuse(BASE.format(2, ONE) + pair, old)  # a helper of the base
    with pytest.raises(TestCommitRejected, match="scope: TestC;"):
        _refuse(BASE.format(1, NEW) + pair, old)


@pytest.mark.parametrize("module", ["pytest", "typing"])
def test_a_module_the_tree_may_hold_is_not_trusted(module):
    made = {"pytest": FIXTURE.replace("{{}}", "pass"), "typing": OVERLOAD}[module]
    word = {"pytest": "fixture", "typing": "overload"}[module]
    for head, name in (
        (f"import {module}", f"{module}.{word}"),
        (f"from {module} import {word}", word),
    ):
        tree = ast.parse(f"{head}\n{made.format(name)}")
        assert not repeated(tree, {"other"})
        assert [n for n, _ in repeated(tree, {module})][:1] == ["test_a"]


@pytest.mark.parametrize("shape", ["property-chain", "fixture", "overload"])
def test_an_untouched_repeat_stays_when_the_rest_raises_a_doubt(shape):
    old = NO_TEST_LOST[shape].replace("{}", ONE)
    _refuse(old + "def test_new():\n    globals()['x'] = setattr\n", old)


def test_every_repeated_name_is_listed_once():
    text = "def test_a(): 1\ndef test_a(): 2\ndef test_a(): 3\ndef test_b(): 1\ndef test_b(): 2\n"
    with pytest.raises(TestCommitRejected, match="scope: test_a, test_b;"):
        _refuse(text)


def test_a_run_with_non_public_tests_does_not_show_the_name():
    with pytest.raises(TestCommitRejected) as err:
        _refuse(FUNC.format(NEW))
    assert "test_a" not in author_reason(err.value, hidden=True)


def test_a_test_commit_with_one_is_refused_beside_a_visible_new_test(project):
    with pytest.raises(TestCommitRejected, match="DEFERRED_TESTS_UNREADABLE: .*: TestA;"):
        _new_tests(project, {F: REGRESSION + CLASS.format(NEW)})

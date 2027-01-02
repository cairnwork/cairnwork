"""More doubts about a decorator, and inherited tests told apart by their class."""

from __future__ import annotations

import pytest
from test_repeated_test_names import FIXTURE, NEW, ONE, OVERLOAD, _refuse

from cairnwork.deferred_overlay import TestCommitRejected

FAKE = "from unittest import mock\nclass fake:\n    def {0}(f):\n        return f\n"
CODE = "def keep(fixture_function=None, **k):\n    return fixture_function\n"
DOUBTS = {
    "module-swapped-by-argument": FAKE.format("fixture")
    + "mock.patch.dict('sys.modules', pytest=fake).start()\nimport pytest\n"
    + FIXTURE.format("pytest.fixture"),
    "module-swapped-by-dict": FAKE.format("fixture")
    + "mock.patch.dict('sys.modules', {'pytest': fake}).start()\nimport pytest\n"
    + FIXTURE.format("pytest.fixture"),
    "typing-swapped": FAKE.format("overload")
    + "mock.patch.dict('sys.modules', typing=fake).start()\nimport typing\n"
    + OVERLOAD.format("typing.overload"),
    "code-written": "import pytest\n"
    + CODE
    + "pytest.fixture.__code__ = keep.__code__\n"
    + FIXTURE.format("pytest.fixture"),
    "code-set": "import pytest\n"
    + CODE
    + "setattr(pytest.fixture, '__code__', keep.__code__)\n"
    + FIXTURE.format("pytest.fixture"),
    "code-written-under-another-name": "import pytest\n"
    + CODE
    + "made = pytest.fixture\nmade.__code__ = keep.__code__\n"
    + FIXTURE.format("pytest.fixture"),
    "overload-code-written": "import typing\n"
    + "typing.overload.__code__ = (lambda func: func).__code__\n"
    + OVERLOAD.format("typing.overload"),
    "internals-written": "import pytest\nfrom _pytest import fixtures\n"
    + "fixtures.FixtureFunctionMarker.__call__ = lambda self, f: f\n"
    + FIXTURE.format("pytest.fixture"),
    "internals-written-by-class": "import pytest\n"
    + "from _pytest.fixtures import FixtureFunctionMarker as Marker\n"
    + "Marker.__call__ = lambda self, f: f\n"
    + FIXTURE.format("pytest.fixture"),
}


@pytest.mark.parametrize("shape", sorted(DOUBTS))
def test_more_ways_to_change_a_decorator_raise_a_doubt(shape):
    with pytest.raises(TestCommitRejected, match="scope: test_a;"):
        _refuse(DOUBTS[shape].replace("{}", NEW))


def test_an_inherited_test_is_told_apart_by_its_class():
    text = (
        "class One:\n    def test_i(self):\n        {}\n"
        "class Two:\n    def test_i(self):\n        {}\n"
        "class TestC(One):\n    pass\nclass TestC(Two):\n    pass\n"
    )
    _refuse(text.format(ONE, NEW), text.format(ONE, NEW))
    with pytest.raises(TestCommitRejected, match="scope: TestC;"):
        _refuse(text.format(NEW, ONE), text.format(ONE, NEW))

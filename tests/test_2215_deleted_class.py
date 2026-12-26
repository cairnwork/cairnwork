"""#2215 (#1072): a deleted class is judged by its own chain, not by a surviving namesake."""

from __future__ import annotations

import pytest

from cairnwork.p2p_collect import classify

_X = "    def test_x(self):\n        pass\n"
_A = "class TestA:\n" + _X
_B = "class TestB:\n" + _X
_GONE = "t.py::TestA::test_x"
_KEPT = "t.py::TestB::test_x"


def _side(new: str, collected=(_KEPT,), base: str = _A + _B, base_ids=(_GONE, _KEPT), exposed=()):
    """``exposed=()``: collect-only ran and reported no live uncollected test."""
    ids, got = set(base_ids), set(collected)
    return classify(ids, got, {"t.py"}, lambda p: new, lambda p: base, exposed=exposed)


@pytest.mark.parametrize(
    "new",
    [
        _B,
        "import pytest\n\n@pytest.mark.slow\n" + _B,
        _B.replace("\n", "\r\n"),
        "\f\n" + _B,
        "class TestB:\n    @staticmethod\n    def test_x():\n        pass\n",
        "class TestB:\n    async  def  test_x(self):\n        pass\n",
    ],
)
def test_a_deleted_class_is_removed_despite_a_surviving_namesake(new: str) -> None:
    assert _side(new).removed == {_GONE}


def test_a_deleted_nested_class_is_removed_despite_a_surviving_sibling() -> None:
    a = "    class TestA:\n        def test_x(self):\n            pass\n"
    b = "    class TestB:\n        def test_x(self):\n            pass\n"
    gone, kept = "t.py::TestO::TestA::test_x", "t.py::TestO::TestB::test_x"
    side = _side("class TestO:\n" + b, (kept,), "class TestO:\n" + a + b, (gone, kept))
    assert side.removed == {gone}


@pytest.mark.parametrize(
    "new",
    [
        # the deleted class's code is still there, where pytest does not collect it
        _B + "class _TestA:\n" + _X,
        _B + "class Helper:\n" + _X,
        "class TestA:\n" + _X + _B.replace("TestB", "TestA") + _B,
        "if False:\n    class TestA:\n        def test_x(self):\n            pass\n" + _B,
        "def make():\n    class TestA:\n        def test_x(self):\n            pass\n" + _B,
        "class TestB:\n" + _X + _X,
        "class TestB:\n" + _X + "class TestB:\n" + _X,
        # still named outside the surviving method
        _B + "TestA = make('test_x')\n",
        _B + "    alias = test_x\n",
        _B + "# test_x\n",
        "from helpers import test_x\n" + _B,
        "class TestB:\n    def test_x(self):\n        self.test_x()\n",
        _B + "def test_x():\n    pass\n",
    ],
)
def test_a_deleted_class_whose_test_is_still_bound_stays_dropped(new: str) -> None:
    assert _side(new).dropped == {_GONE}


def test_a_class_renamed_to_a_new_test_class_stays_dropped() -> None:
    side = _side(_B + "class TestC:\n" + _X, (_KEPT, "t.py::TestC::test_x"))
    assert side.dropped == {_GONE}


def test_a_surviving_namesake_that_is_no_longer_collected_stays_dropped() -> None:
    assert _side(_B, collected=()).dropped == {_GONE, _KEPT}


@pytest.mark.parametrize("exposed", [None, ("t.py::_TestA::test_x",)])
def test_without_a_clean_runtime_fact_the_deletion_stays_dropped(exposed) -> None:
    assert _side(_B, exposed=exposed).dropped == {_GONE}

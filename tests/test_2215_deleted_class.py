"""#2215 (#1072): a deleted class is judged by its own chain, not by a surviving namesake."""

from __future__ import annotations

import pytest

from cairnwork import p2p_classify_child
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


def test_a_namesake_collected_in_another_file_excuses_nothing() -> None:
    other = "u.py::TestB::test_x"
    side = _side(_B, (other,), _A + _B, (_GONE, other))
    assert side.dropped == {_GONE}


def test_a_kept_class_that_now_inherits_the_namesake_stays_dropped() -> None:
    # only a deleted class looks past a namesake: TestA is still there and would run TestB's
    new = _B + "class TestA(TestB):\n    def __init__(self):\n        pass\n"
    assert _side(new).dropped == {_GONE}


def test_a_name_spelled_another_way_with_the_plain_one_in_a_default_stays_dropped() -> None:
    new = "class TestB:\n    def \uff54est_x(self, a='def test_x'):\n        pass\n"
    assert _side(new).dropped == {_GONE}


def test_many_deleted_classes_with_one_name_look_for_hidden_copies_once(monkeypatch) -> None:
    gone = [f"t.py::TestA{n}::test_x" for n in range(6)]
    base = "".join(f"class TestA{n}:\n" + _X for n in range(6)) + _B
    asked = []
    real = p2p_classify_child._hidden
    monkeypatch.setattr(p2p_classify_child, "_hidden", lambda *a: asked.append(a[2:4]) or real(*a))
    payload = {
        "base_ids": [*gone, _KEPT],
        "test_ids": [_KEPT],
        "edited": ["t.py"],
        "exposed": [],
        "changed_test_files": ["t.py"],
        "sources": {"base": {"t.py": base}, "test": {"t.py": _B}},
    }
    got = p2p_classify_child.classify_payload(payload)
    assert got == {"removed": gone, "dropped": []}
    assert asked == [("test_x", "t.py")]


@pytest.mark.parametrize(
    "deleted, hidden",
    [
        (("t.py::TestA::test_x", "u.py::TestA::test_x"), "t.py::TestA::test_x"),
        (("t.py::TestA::test_x", "t.py::TestA::test_y"), "t.py::TestA::test_x"),
    ],
    ids=["same-name-other-file", "same-file-other-name"],
)
def test_a_hidden_copy_counts_only_for_its_own_file_and_name(deleted, hidden) -> None:
    def body(names):
        return "".join(f"    def {n}(self):\n        pass\n" for n in names)

    base, test, kept = {}, {}, []
    for path in sorted({node.split("::")[0] for node in deleted}):
        gone = [node.split("::")[2] for node in deleted if node.startswith(path)]
        base[path] = "class TestA:\n" + body([*gone, "test_z"])
        test[path] = "class TestA:\n" + body(["test_z"])
        kept.append(f"{path}::TestA::test_z")
    test["t.py"] += "class _T:\n" + body(["test_x"])
    got = p2p_classify_child.classify_payload(
        {
            "base_ids": [*deleted, *kept],
            "test_ids": kept,
            "edited": list(base),
            "exposed": [],
            "changed_test_files": list(base),
            "sources": {"base": base, "test": test},
        }
    )
    assert got == {"removed": [n for n in deleted if n != hidden], "dropped": [hidden]}

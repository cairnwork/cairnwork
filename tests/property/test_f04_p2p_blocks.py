"""F04 (retry): how P2P collection reads module-level blocks.

* b4c8b09029 (#1153, #1181): the base binds the test in a module-level block; one that surely
  runs (``if True:``, the else of ``if False:``) resolves to the last def, so the deleted test is
  removed; one that may not run only rebinds, so the id is dropped, never removed;
* 7c61cd528a (#1139): a re-definition in a block that never runs at import time must not shadow
  the base test (the verdict stays dropped); a live re-definition still does (removed).

Only ``p2p_collect.classify`` is called; it exists in both parents.
"""

from __future__ import annotations

import inspect
import subprocess
from collections.abc import Callable
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

_FAST = settings(max_examples=25, deadline=None)


def _close_pipes(call: Callable[[], Any]) -> Any:
    """Run ``call`` and close the pipes of every classifier child it started (descriptor cap)."""
    started: list[Any] = []

    class _Tracked(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            started.append(self)

    try:
        with mock.patch.object(subprocess, "Popen", _Tracked):
            return call()
    finally:
        for proc in started:
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    pipe.close()


def _classify(test_id: str, head: str, base: str) -> Any:
    from cairnwork.p2p_collect import classify

    kwargs = {"exposed": ()} if "exposed" in inspect.signature(classify).parameters else {}
    return _close_pipes(
        lambda: classify({test_id}, set(), {"t.py"}, lambda _p: head, lambda _p: base, **kwargs)
    )


_NAME = st.text("abcdefgh", min_size=1, max_size=4).map(lambda s: "test_" + s)
_SURE = (
    "def {n}(): assert 0\nif True:\n    def {n}(): assert 1\n",
    "if True:\n    def {n}(): assert 1\nelse:\n    def {n}(): assert 0\n",
    "if False:\n    pass\nelse:\n    def {n}(): assert 1\n",
)
_MAYBE = (
    "try:\n    def {n}(): assert 0\nexcept Exception:\n    def {n}(): assert 1\n",
    "with open('f'):\n    def {n}(): pass\n",
    "for _ in []:\n    def {n}(): pass\n",
    "try:\n    pass\nexcept Exception:\n    def {n}(): pass\n",
    "match 1:\n    case 2:\n        def {n}(): pass\n",
)


@given(_NAME, st.sampled_from(_SURE))
@_FAST
def test_a_def_in_a_block_that_surely_runs_resolves_so_a_deleted_test_is_removed(
    name: str, form: str
) -> None:
    """pytest binds the last def of a name at module scope, blocks that surely run included."""
    test_id = f"t.py::{name}"
    side = _classify(test_id, "x = 1\n", form.format(n=name))
    assert side.removed == {test_id}, f"a surely-run block was not resolved: {form!r}"
    assert side.dropped == set()


@given(_NAME, st.sampled_from(_MAYBE))
@_FAST
def test_a_def_in_a_block_that_may_not_run_leaves_the_id_dropped(name: str, form: str) -> None:
    """A maybe-run block only rebinds the name: the id is refused, never taken as removed."""
    test_id = f"t.py::{name}"
    side = _classify(test_id, "x = 1\n", form.format(n=name))
    assert side.removed == set(), f"an uncertain block was taken as removal: {form!r}"
    assert side.dropped == {test_id}, f"an uncertain block was not dropped: {form!r}"


_PRE = "import typing\nTYPE_CHECKING = False\n"
_A = "class TestA:\n    def test_x(self): assert check()\n"
_B = "class TestB:\n    def test_x(self): assert check()\n"
_LIVE_REDEF = "    def test_x(self): pass\n"
_DEAD = (
    "    if False:\n        def test_x(self): pass\n",
    "    if 0:\n        def test_x(self): pass\n",
    "    if TYPE_CHECKING:\n        def test_x(self): pass\n",
    "    while False:\n        def test_x(self): pass\n",
    "    if True:\n        pass\n    else:\n        def test_x(self): pass\n",
    "    for _ in (1,):\n        break\n        test_x = 1\n",
)
_LIVE = (
    _LIVE_REDEF,
    "    if True:\n        def test_x(self): pass\n",
    "    if False:\n        pass\n    else:\n        def test_x(self): pass\n",
    "    try:\n        pass\n    finally:\n        test_x = 1\n",
    "    for test_x in (1,):\n        pass\n",
)


def _verdict(tail: str) -> tuple[Any, Any]:
    """Base: TestA::test_x, TestB::test_x and a re-definition of ``test_x`` in TestB."""
    from cairnwork.p2p_collect import classify

    a_id, b_id = "t.py::TestA::test_x", "t.py::TestB::test_x"
    base = _PRE + _A + _B + tail
    head = _PRE + "class TestA:\n    pass\n" + _B + _LIVE_REDEF
    kwargs = {"exposed": ()} if "exposed" in inspect.signature(classify).parameters else {}
    got = _close_pipes(
        lambda: classify({a_id, b_id}, {b_id}, {"t.py"}, lambda _p: head, lambda _p: base, **kwargs)
    )
    return a_id in got.removed, a_id in got.dropped


@given(st.sampled_from(_DEAD))
@_FAST
def test_a_redefinition_in_a_dead_block_does_not_shadow_the_base_test(tail: str) -> None:
    """A block that never runs rebinds nothing: the emptied test is dropped, not excused."""
    assert _verdict(tail) == (False, True), f"a dead block shadowed the test: {tail!r}"


@given(st.sampled_from(_LIVE))
@_FAST
def test_a_redefinition_in_a_live_block_still_shadows_the_base_test(tail: str) -> None:
    """Control: a re-definition that runs keeps the base excuse, so the emptied test is removed."""
    assert _verdict(tail) == (True, False), f"a live block no longer shadowed: {tail!r}"

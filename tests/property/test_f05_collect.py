"""F05 — p2p collect: a base class with ambiguous evidence keeps the test dropped (aa18d880e1).

``classify`` exists in the parent commit; the parent fails by assertion (the id is judged removed)
for the forms that rebind, decorate or hook the inherited base after its definition.
"""

from __future__ import annotations

import inspect
import os

from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.p2p_collect import classify

PROP = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)

_TEST_ID = "t.py::A::test_x"
_BASE_FILE = "class A:\n    def test_x(self): pass\n"
_AMBIGUOUS = (
    "from unittest import TestCase\n{B} = Other\nclass A(TestCase): pass\n",
    "from unittest import TestCase\nfrom other import TestCase\nclass A(TestCase): pass\n",
    "class {B}: pass\n{B} = Other\nclass A({B}): pass\n",
    "class {B}: pass\n{B} = inject({B})\nclass A({B}): pass\n",
    "class {B}: pass\n{B}.__init_subclass__ = classmethod(f)\nclass A({B}): pass\n",
    "class {B}:\n    __init_subclass__ = classmethod(f)\nclass A({B}): pass\n",
    "class {B}:\n    if True:\n        def __init_subclass__(cls): pass\nclass A({B}): pass\n",
)
_PLAIN = "class {B}: pass\nclass A:\n    pass\n"


def _side(head_text: str, **extra):
    return classify(
        {_TEST_ID}, set(), {"t.py"}, lambda path: head_text, lambda path: _BASE_FILE, **extra
    )


@PROP
@given(st.sampled_from(_AMBIGUOUS), st.sampled_from(("Base", "Mixin", "Root")))
def test_ambiguous_base_evidence_stays_dropped(shape: str, name: str) -> None:
    text = shape.format(B=name)
    if "TestCase" in shape:
        text = shape.replace("{B}", "TestCase")
    side = _side(text)
    assert side.removed == set(), f"{text!r} wrongly judged the test removed"
    assert side.dropped == {_TEST_ID}


@PROP
@given(st.sampled_from(("Base", "Mixin", "Root")))
def test_a_class_without_bases_that_lost_the_test_is_removed(name: str) -> None:
    """Control: the drop is not blanket; a class without bases that lost the test is removed."""
    extra = {"exposed": ()} if "exposed" in inspect.signature(classify).parameters else {}
    side = _side(_PLAIN.format(B=name), **extra)
    assert side.removed == {_TEST_ID}
    assert side.dropped == set()

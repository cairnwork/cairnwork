"""#1734 (Refs #1342) as a property. A ``pytest_plugins`` value the reach check cannot read is
refused, never judged unreachable: any call anywhere in the value, in any binding form, and a
``with`` binding of a bare name, attribute or item. Literal strings, lists, tuples, sets and ``+``
stay readable. (The import-binding half is asserted in test_f15_unreadable_failclosed.py.)"""

from __future__ import annotations

import ast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.conftest_reach import reached_change

UNREADABLE = "has an unreadable pytest_plugins with-binding"
LITERALS = st.recursive(
    st.sampled_from(["'json'", "'os.path'", "''"]),
    lambda inner: st.one_of(
        st.lists(inner, max_size=2).map(lambda xs: "[" + ", ".join(xs) + "]"),
        st.lists(inner, max_size=2).map(lambda xs: "(" + "".join(x + ", " for x in xs) + ")"),
        st.tuples(inner, inner).map(lambda p: f"{p[0]} + {p[1]}"),
    ),
    max_leaves=4,
)
CALLS = ["f({})", "list({})", "tuple({})", "m.g({})", "['json', f({})]", "{} + str(1)", "[*f({})]"]
BINDINGS = [
    "pytest_plugins = {}",
    "pytest_plugins: list = {}",
    "pytest_plugins += {}",
    "(pytest_plugins := {})",
    "pytest_plugins.extend({})",
    "for pytest_plugins in {}:\n    pass",
    "with {} as pytest_plugins:\n    pass",
]
OPAQUE = ["names", "mod.names", "table['x']", "mod.a.b"]


def _reach(text: str) -> str:
    conftest = "tests/conftest.py"
    return reached_change(
        conftest, ast.parse(text), frozenset(), frozenset({conftest}), lambda _path: ast.parse("")
    )


@given(st.sampled_from(BINDINGS), st.sampled_from(CALLS), LITERALS)
@example("pytest_plugins = {}", "f({})", "['json']")  # the bug: judged on the literal inside
@example("pytest_plugins += {}", "list({})", "'json'")
@example("with {} as pytest_plugins:\n    pass", "f({})", "'json'")
def test_a_call_in_the_value_is_unreadable_in_every_binding_form(binding, call, literal):
    text = binding.format(call.format(literal))
    got = _reach(text)
    assert got == UNREADABLE, f"{text!r}: {got!r}"


@given(st.sampled_from(OPAQUE), st.booleans())
@example("names", True)  # the bug: nullcontext was seen through to a name and judged readable
@example("table['x']", True)
@example("names", False)
def test_a_with_binding_of_a_name_attribute_or_item_is_unreadable(value, wrapped):
    expr = f"nullcontext({value})" if wrapped else value
    text = f"from contextlib import nullcontext\nwith {expr} as pytest_plugins:\n    pass"
    got = _reach(text)
    assert got == UNREADABLE, f"{text!r}: {got!r}"


@given(st.sampled_from([b for b in BINDINGS if not b.startswith("with")]), LITERALS)
@example("pytest_plugins = {}", "['json']")
def test_a_literal_value_stays_readable(binding, literal):
    text = binding.format(literal)
    got = _reach(text)
    assert got == "", f"{text!r}: {got!r}"

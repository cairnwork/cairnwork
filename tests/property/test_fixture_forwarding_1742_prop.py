"""#1742 (Refs #1604) as a property. A ``name=`` that is not a string literal is refused, with one
exemption: a bare parameter of the module's own top-level ``def fixture`` (pytest's factory), on a
call whose nearest enclosing function is that ``fixture``. No other wrapper, method, nested
function or lambda inherits it, whether or not the module also holds the real factory."""

from __future__ import annotations

import ast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_overlay
from cairnwork.fixture_forms import registered

# a real top-level factory: the module "defines fixture" in every case
HEAD = "import pytest\n\n\ndef fixture(fn=None, **kw):\n    return pytest.fixture(fn, **kw)\n\n\n"
SCOPES = ["def fixture", "async def fixture", "def mk", "class C", "if True"]
PARAMS = {"plain": "n", "keyword only": "*, n", "star": "*n", "double star": "**n"}


def _module(scopes: list[str], params: str, lam: bool, value: str) -> str:
    call = f"pytest.fixture(name={value})"
    body = f"(lambda {PARAMS[params]}: {call})" if lam else call
    functions = [i for i, scope in enumerate(scopes) if "def " in scope]
    lines = []
    for depth, scope in enumerate(scopes):
        head = scope
        if depth in functions:  # every function takes ``n``
            head = f"{scope}({PARAMS[params]})"
        lines.append("    " * depth + head + ":")
    lines.append("    " * len(scopes) + body)
    return HEAD + "\n".join(lines) + "\n"


def _exempt(scopes: list[str], lam: bool, value: str) -> bool:
    real = [scope for scope in scopes if scope != "if True"]
    return value == "n" and not lam and real in (["def fixture"], ["async def fixture"])


@given(
    st.lists(st.sampled_from(SCOPES), min_size=1, max_size=4),
    st.sampled_from(sorted(PARAMS)),
    st.booleans(),
    st.sampled_from(["n", "n", "str(n)", "other", "n + other"]),
)
@example(["def mk"], "plain", False, "n")  # the bug: any wrapper in such a module was exempt
@example(["def fixture", "def mk"], "plain", False, "n")
@example(["class C", "def fixture"], "plain", False, "n")
@example(["def fixture"], "plain", True, "n")
@example(["def fixture"], "plain", False, "n")
@example(["if True", "def fixture"], "keyword only", False, "n")
def test_only_the_top_level_factory_may_forward_its_name(scopes, params, lam, value):
    tree = ast.parse(_module(scopes, params, lam, value))
    if _exempt(scopes, lam, value):
        registered(tree)
        return
    with pytest.raises(deferred_overlay.TestCommitRejected, match="not a string literal"):
        registered(tree)

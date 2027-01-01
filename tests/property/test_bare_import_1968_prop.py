"""#1968 (Refs #1966): ``import inspect`` / ``import types`` written inside a function body, whose
name is only used for plain reads of a few listed attributes, is no sys.path signal; the same
reads with the import at module or class level, or any wider use of the name, stay a signal."""

from __future__ import annotations

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.sys_path_scan import scan_sys_path_blob

# one plain read of every listed attribute, in the call shape the exemption allows
_USES = {
    "inspect": [
        "inspect.signature(x).parameters",
        "inspect.signature(x, follow_wrapped=False).return_annotation",
        "inspect.isclass(x)",
        "inspect.isfunction(x)",
        "inspect.ismethod(x)",
        "inspect.iscoroutinefunction(x)",
        "inspect.getdoc(x)",
        "inspect.cleandoc(x)",
        "inspect.Parameter.empty",
    ],
    "types": [
        "types.SimpleNamespace(a=x, b=1)",
        "types.MethodType(x, 1)",
        "types.GeneratorType",
        "types.NoneType",
        "types.GenericAlias",
        "types.MappingProxyType(x)",
    ],
}
_SCOPES = {  # the import and the reads share one function body
    "def": ("def f(x):\n", "    "),
    "async": ("async def f(x):\n", "    "),
    "nested": ("def f(x):\n    def g():\n", "        "),
    "method": ("class C:\n    def f(self, x):\n", "        "),
}
# wider uses of the module name ``{m}``, each added to the same body
_WIDER = {
    "bare name": "print({m})",
    "bound to another name": "y = {m}",
    "unlisted attribute": "{m}.{other}",
    "attribute store": "{m}.{other} = x",
    "name rebound": "{m} = x",
    "name deleted": "del {m}",
}
_WIDER_CALLS = {  # call shapes that may run code they were handed
    "inspect": [
        "inspect.signature(x, eval_str=True).parameters",
        "inspect.signature(x, globals=x).parameters",
        "inspect.signature(*x).parameters",
        "inspect.isclass(x, 1)",
        "inspect.signature(x).replace(parameters=x)",
        "s = inspect.signature",
    ],
    "types": ["types.SimpleNamespace(**x)", "types.MethodType(*x)"],
}
_MODULES = st.sampled_from(sorted(_USES))


@st.composite
def _bodies(draw):
    module = draw(_MODULES)
    uses = draw(st.lists(st.sampled_from(_USES[module]), min_size=1, max_size=4))
    return module, uses


def _source(scope: str, module: str, lines: list[str]) -> bytes:
    head, pad = _SCOPES[scope]
    body = [f"import {module}", *lines]
    return (head + "".join(f"{pad}{line}\n" for line in body)).encode()


@given(_bodies(), st.sampled_from(sorted(_SCOPES)))
@example(("inspect", _USES["inspect"]), "def")
@example(("types", _USES["types"]), "async")
def test_a_function_local_import_with_plain_reads_is_no_signal(body, scope: str) -> None:
    module, uses = body
    assert scan_sys_path_blob(_source(scope, module, uses)) is False


@given(_bodies(), st.sampled_from(["module", "class"]))
@example(("inspect", ["inspect.isclass(x)"]), "module")
@example(("types", ["types.NoneType"]), "class")
def test_the_same_reads_stay_a_signal_outside_a_function_body(body, level: str) -> None:
    """A module or class level import leaves a name other code can reach."""
    module, uses = body
    lines = [f"import {module}", "x = 1", *uses]
    if level == "class":
        lines = ["class C:", *(f"    {line}" for line in lines)]
    assert scan_sys_path_blob(("\n".join(lines) + "\n").encode()) is True


@given(
    _bodies(),
    st.sampled_from(sorted(_SCOPES)),
    st.sampled_from(sorted(_WIDER)),
    st.from_regex(r"z[a-z]{1,8}", fullmatch=True),
)
@example(("inspect", ["inspect.isclass(x)"]), "def", "bare name", "zz")
@example(("types", ["types.NoneType"]), "def", "unlisted attribute", "zz")
def test_one_wider_use_of_the_name_keeps_the_signal(body, scope, wider, other) -> None:
    module, uses = body
    extra = _WIDER[wider].format(m=module, other=other)
    assert scan_sys_path_blob(_source(scope, module, [*uses, extra])) is True, extra


@given(_bodies(), st.sampled_from(sorted(_SCOPES)), st.data())
def test_a_call_shape_that_may_run_code_keeps_the_signal(body, scope, data) -> None:
    module, uses = body
    extra = data.draw(st.sampled_from(_WIDER_CALLS[module]))
    assert scan_sys_path_blob(_source(scope, module, [*uses, extra])) is True, extra


def test_the_listed_attributes_are_the_ones_generated_here() -> None:
    """The allowlist is the limit of the exemption: a new entry has to be added here too."""
    from cairnwork.sys_path_benign import SAFE_ATTRS

    used = {m: {u.split(".")[1].split("(")[0] for u in uses} for m, uses in _USES.items()}
    assert SAFE_ATTRS == used

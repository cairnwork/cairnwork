"""Calls through non-definition bindings must remain outside the pickle allowance."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict

_PREFIX = 'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n'
_TRIGGER = (
    "class Evil:\n    def __reduce__(self):\n        return invoke, (f.write, b'x')\no = Evil()\n"
)


@pytest.mark.parametrize(
    "shape",
    [
        "def invoke(fn, *args):\n    return fn(*args)",
        "def invoke(*, fn):\n    return fn(b'x')",
        "def invoke(*args):\n    return args[0](b'x')",
        "def invoke(**kwargs):\n    return kwargs['fn'](b'x')",
        "def invoke(fn=f.write):\n    return fn(b'x')",
        "invoke = lambda fn: fn(b'x')",
        "def outer(fn):\n    def invoke():\n        return fn(b'x')\n    return invoke()",
        "def invoke(fn):\n    g = fn\n    return g(b'x')",
        "def invoke():\n    for fn in (f.write,):\n        return fn(b'x')",
        "def invoke():\n    with open('x.pkl', 'wb') as fn:\n        return fn.write(b'x')",
        (
            "def invoke():\n    try:\n        raise ValueError()\n"
            "    except ValueError as fn:\n        return fn.args"
        ),
        "def invoke():\n    return [fn(b'x') for fn in (f.write,)]",
        "def invoke():\n    return (fn := f.write)(b'x')",
        "def invoke(fn):\n    return fn.write(b'x')",
        "def invoke(method):\n    return method(b'x')",
    ],
    ids=[
        "positional-parameter",
        "keyword-only-parameter",
        "args-element",
        "kwargs-value",
        "default-argument-value",
        "lambda-parameter",
        "nested-closure-parameter",
        "local-parameter-alias",
        "for-target",
        "with-target",
        "except-target",
        "comprehension-variable",
        "walrus-target",
        "parameter-attribute",
        "bound-method-argument",
    ],
)
def test_calls_through_non_definition_bindings_refuse(shape: str) -> None:
    source = _PREFIX + shape + "\n" + _TRIGGER
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("REFUSED")


@pytest.mark.parametrize("magic", ["__reduce__", "__getstate__", "__setstate__"])
def test_non_definition_call_is_reached_from_pickle_magic(magic: str) -> None:
    if magic == "__reduce__":
        body = "return invoke, (f.write, b'x')"
    elif magic == "__getstate__":
        body = "invoke(f.write)\n        return {}"
    else:
        body = "invoke(f.write)"
    method = f"    def {magic}(self, *args):\n        {body}"
    source = (
        _PREFIX + "def invoke(fn):\n    return fn(b'x')\nclass Evil:\n" + method + "\no = Evil()\n"
    )
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("REFUSED")


def test_local_def_and_class_calls_remain_accepted() -> None:
    source = (
        'import pickle\nf = open("x.pkl", "wb")\n'
        "def helper(value):\n    return value\n"
        "class Factory:\n    pass\n"
        "pickle.dump(helper(Factory()), f)\n"
    )
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")

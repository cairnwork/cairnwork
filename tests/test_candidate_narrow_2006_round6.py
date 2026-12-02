"""Round 6 floor probes for ``os`` references anywhere in a candidate module."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "extra",
    [
        '@os.system("evil")\ndef f():\n    pass',
        'def f(x=os.system("evil")):\n    pass',
        'def f(x: os.system("evil")):\n    pass',
        'f = lambda: os.system("evil")',
        '[os.system("evil") for x in items]',
        "f\"{os.system('x')}\"",
        'def outer():\n    def inner(x=os.system("evil")):\n        pass',
        '@os.system("evil")\nclass C:\n    pass',
        "x = os.name",
        "def inner():\n    os = object()\n    return os",
    ],
    ids=[
        "function-decorator",
        "default-argument",
        "annotation",
        "lambda-body",
        "comprehension",
        "f-string",
        "nested-default",
        "class-decorator",
        "os-name-read",
        "nested-rebind",
    ],
)
def test_round6_os_names_anywhere_are_refused(extra: str) -> None:
    source = 'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n' + extra
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open(os.path.join(tmp, "x.pkl"), "wb")\npickle.dump(o, f)',
        'import os\nos.environ.setdefault("TZ", "UTC")',
        'import os\nos.environ.setdefault("LANG", "C.UTF-8")',
    ],
    ids=["allowlisted-join", "allowlisted-tz", "allowlisted-lang"],
)
def test_round6_allowlisted_os_shapes_remain_accepted(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")

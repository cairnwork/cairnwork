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


@pytest.mark.parametrize(
    "extra",
    [
        "from os import system",
        "from os import system as s",
        "from os import *",
        "from os.path import join",
        "from posix import system",
        "import posix",
        "from nt import system",
        'io.os.system("evil")',
        'tempfile._os.system("evil")',
    ],
    ids=[
        "from-os",
        "from-os-alias",
        "from-os-star",
        "from-os-path-no-os-binding",
        "from-posix",
        "import-posix",
        "from-nt",
        "attribute-os",
        "attribute-private-os",
    ],
)
def test_round7_os_import_and_attribute_family_is_refused(extra: str) -> None:
    source = 'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n' + extra
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open(os.path.join(tmp, "x.pkl"), "wb")\npickle.dump(o, f)',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.putenv("TZ", "UTC")',
    ],
    ids=["honest-join", "allowlisted-putenv"],
)
def test_round7_honest_os_shapes_remain_accepted(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "probe",
    [
        'import os as o\no.system("x")',
        'import os as _x\n_x.system("x")',
        'import os.path as p\np.join("a")',
        "import os.path as p\np.genericpath",
        "import os.path",
        'from shutil import os as q\nq.system("x")',
        'from tempfile import _os\n_os.system("x")',
        'import subprocess\nsubprocess.run(["x"])',
        'from subprocess import run\nrun(["x"])',
        "try:\n    pass\nexcept Exception as os:\n    pass",
        'f = open(os.path.join(helper(), "x.pkl"), "wb")',
        'f = open(os.path.join(tmp.mkdir(), "x.pkl"), "wb")',
        'f = open(os.path.join((q:=helper()), "x.pkl"), "wb")',
        'def f():\n    import os as o\n    o.system("x")',
    ],
    ids=[
        "os-alias",
        "private-os-alias",
        "os-path-alias-join",
        "os-path-alias-attribute",
        "unused-os-path-import",
        "shutil-os-export",
        "tempfile-private-os-export",
        "subprocess-module",
        "subprocess-function-export",
        "exception-handler-os-binding",
        "join-call-argument",
        "join-attribute-call-argument",
        "join-walrus-argument",
        "function-body-os-alias",
    ],
)
def test_round8_pickle_dump_exemption_refuses_import_and_binding_families(probe: str) -> None:
    source = 'import os, stat\nimport pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n' + probe
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open(os.path.join(tmp, "x.pkl"), "wb")\npickle.dump(o, f)',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.putenv("TZ", "UTC")',
        'import pickle\nfrom pathlib import Path\nf = open("x.pkl", "wb")\npickle.dump(o, f)',
    ],
    ids=["name-and-literal-join", "literal-open-with-allowlisted-putenv", "no-os-with-pathlib"],
)
def test_round8_honest_pickle_dump_shapes_remain_accepted(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")

"""Round 4 floor probes for candidate serialization and environment allowances."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941_g5 import _cand, verdict


@pytest.mark.parametrize(
    "path",
    ["x。pth.pkl", "x．pth.pkl", "x.pth.pkl ", "dir。/x.pkl"],
    ids=["ideographic-dot", "fullwidth-dot", "trailing-space", "constant-directory"],
)
def test_round4_non_ascii_or_space_paths_are_refused(path: str) -> None:
    source = f'import pickle\nf = open({path!r}, "wb")\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "prefix",
    [
        "from gzip import open\n",
        "from os import open\n",
        "import builtins as open\n",
        "def open(p, m): pass\n",
        "open = something\n",
        "def f(open):\n    pass\n",
        "def f():\n    global open\n",
        "def f():\n    open = something\n",
        "for open in things:\n    pass\n",
        "with x as open:\n    pass\n",
        "try:\n    pass\nexcept E as open:\n    pass\n",
        "def f(*open):\n    pass\n",
        "def f(**open):\n    pass\n",
    ],
    ids=[
        "gzip-import",
        "os-import",
        "builtins-alias",
        "function",
        "assignment",
        "parameter",
        "global",
        "nested-assignment",
        "for-target",
        "with-target",
        "exception-target",
        "varargs",
        "kwargs",
    ],
)
def test_round4_shadowed_open_is_refused(prefix: str) -> None:
    source = prefix + 'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "extra",
    ["f.name", "f.seek(0)", "f.truncate()", 'os.rename(f.name, "x.pth")', "g = f", "consume(f)"],
    ids=["name", "seek", "truncate", "rename", "alias", "passed-to-call"],
)
def test_round4_extra_handle_use_is_refused(extra: str) -> None:
    source = f'import pickle\nf = open("x.pkl", "wb")\n{extra}\npickle.dump(o, f)'
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle\nwith open("data.pkl", "wb") as f:\n    pickle.dump(o, f)',
        'import pickle, os\nf = open(os.path.join(tmp, "x.pickle"), "wb")\n'
        "pickle.dump(o, f)\nf.close()",
        "import pickle, io\npickle.dump(o, io.BytesIO())",
        "import pickle\npickle.dumps(o)",
    ],
    ids=["context-manager", "path-join-and-close", "bytesio", "dumps"],
)
def test_round4_safe_serialization_shapes_remain_allowed(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "source",
    [
        'def test_x(monkeypatch=evil):\n    monkeypatch.setenv("TZ", "UTC")',
        '@pytest.mark.parametrize("monkeypatch", [evil])\n'
        'def test_x(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        "@pytest.fixture\ndef monkeypatch():\n    pass\n\n"
        'def test_x(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        '@some_decorator\ndef test_x(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        'def test_x(*monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        'def test_x(**monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        'def test_x(*, monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        "def outer(monkeypatch):\n    def inner(monkeypatch=evil):\n"
        '        monkeypatch.setenv("TZ", "UTC")',
        'def test_x(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")\n\n'
        "class C:\n    monkeypatch = evil",
    ],
    ids=[
        "default",
        "decorator-parameter",
        "fixture-shadow",
        "decorator",
        "varargs",
        "kwargs",
        "keyword-only",
        "nested-parameter",
        "class-binding",
    ],
)
def test_round4_rebound_monkeypatch_and_os_are_refused(source: str) -> None:
    assert verdict(_cand(source, "\n")).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [
        'def test_tz(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        '@pytest.mark.parametrize("n", [1, 2])\n'
        'def test_tz(monkeypatch):\n    monkeypatch.setenv("TZ", "UTC")',
        'import os\nos.environ.setdefault("TZ", "UTC")',
        'import os\nos.environ.setdefault("LANG", "C.UTF-8")',
    ],
    ids=["fixture-parameter", "ordinary-parametrize", "setdefault-tz", "setdefault-lang"],
)
def test_round4_safe_environment_shapes_remain_allowed(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "source",
    [
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.system("evil")',
        'import pickle, io, os\npickle.dump(o, io.BytesIO())\nos.system("evil")',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.popen("evil")',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.execv("x", [])',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\ngetattr(os, "system")',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nx = os',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.path.realpath("x")',
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nx = os.environ["PATH"]',
    ],
    ids=[
        "system-file-handle",
        "system-bytesio",
        "popen",
        "execv",
        "getattr",
        "os-as-value",
        "realpath",
        "environ-read",
    ],
)
def test_round4_os_escape_uses_are_refused(source: str) -> None:
    assert verdict(_cand(source, "\n")).startswith("REFUSED")

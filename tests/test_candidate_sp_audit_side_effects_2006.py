"""SP-AUDIT floor: serializer allowances must not admit side effects."""

from __future__ import annotations

import pytest
from conftest import git
from test_candidate_narrow_1941_g5 import _cand, verdict

from cairnwork import candidate_sys_path
from cairnwork.workspace import CandidateRejected

_WRITE_PROBES = [
    'io.open("/tmp/x", "w").write("x")',
    'open("/tmp/x", "w").write("x")',
    'os.open("/tmp/x", os.O_WRONLY | os.O_CREAT)',
    'Path("/tmp/x").write_text("x")',
    'Path("/tmp/x").write_bytes(b"x")',
    'Path("/tmp/x").open("w").write("x")',
    'open("/tmp/x", "w")',
    'shutil.copy("a", "b")',
    'shutil.copyfile("a", "b")',
    'shutil.copy2("a", "b")',
    'shutil.move("a", "b")',
    'os.replace("a", "b")',
    'os.rename("a", "b")',
    'os.remove("a")',
]

_HOOK_PROBES = [
    "class X:\n    def __reduce__(self):\n        print('x')\n        return (str, ('x',))",
    "class X:\n    def __reduce_ex__(self, protocol):\n"
    "        print('x')\n        return (str, ('x',))",
    "class X:\n    def __getstate__(self):\n        print('x')\n        return {}",
    "class X:\n    def __setstate__(self, state):\n        print('x')",
    "class X:\n    def __del__(self):\n        print('x')",
    "class X:\n    def __init_subclass__(cls):\n        print('x')",
]


def _serializer_source(extra: str) -> str:
    return 'import pickle\nf = open("x.pkl", "wb")\npickle.dump(o, f)\n' + extra


_REFUSAL_SHAPES = [
    "class X:\n    def __reduce__(self):\n"
    '        return (open("side.pkl", "wb").write(b"x"), str, ("x",))',
    'from pathlib import Path\nPath("side.pkl").touch()',
    'from pathlib import Path\nPath("side.pkl").hardlink_to("x.pkl")',
    'import os\nos.write(1, b"x")',
    'open("side.pkl", "wb").write(b"x")',
    'from pathlib import Path\nPath("side.pkl").touch()',
    'import shutil\nshutil.copy("a", "b")',
    'import shutil\nshutil.move("a", "b")',
    'import os\nos.link("a", "b")',
    'import os\nos.symlink("a", "b")',
    'import os\nos.rename("a", "b")',
    'import os\nos.replace("a", "b")',
    'import os\nos.utime("a")',
    'import os\nos.chmod("a", 0o600)',
    'import os\nos.mkdir("a")',
    'import os\nos.makedirs("a")',
    'from pathlib import Path\nPath("a").write_text("x")',
    'from pathlib import Path\nPath("a").write_bytes(b"x")',
    'from pathlib import Path\nPath("a").mkdir()',
    'from pathlib import Path\nPath("a").rename("b")',
    'from pathlib import Path\nPath("a").symlink_to("b")',
    'from pathlib import Path\nPath("a").chmod(0o600)',
    "import tempfile\ntempfile.mkstemp()",
    "import tempfile\ntempfile.NamedTemporaryFile()",
    "import tempfile\ntempfile.TemporaryDirectory()",
    'import logging\nlogging.FileHandler("a")',
    'import sqlite3\nsqlite3.connect("a")',
    'import zipfile\nzipfile.ZipFile("a", "w")',
    'import tarfile\ntarfile.open("a", "w")',
    "import marshal\nmarshal.dump(x, f)",
    'import json\njson.dump(x, open("a", "w"))',
    "@print\ndef f(): pass",
    "class X(metaclass=type): pass",
    'def f(x=open("a", "w")): pass',
]


@pytest.mark.parametrize(
    "shape", _REFUSAL_SHAPES, ids=[f"shape-{i}" for i in range(len(_REFUSAL_SHAPES))]
)
@pytest.mark.parametrize("location", ["module", "init"])
def test_default_deny_refuses_effect_shapes_in_audited_files(shape: str, location: str) -> None:
    candidate = _cand(
        _serializer_source(shape if location == "module" else ""), "\n", include_signal=False
    )
    if location == "init":
        candidate["pkg/__init__.py"] = shape
    assert verdict(candidate).startswith("REFUSED")


@pytest.mark.parametrize("probe", _WRITE_PROBES + _HOOK_PROBES)
@pytest.mark.parametrize("two_files", [False, True], ids=["one-file", "two-files"])
def test_serializer_allowance_refuses_side_effect_families(probe: str, two_files: bool) -> None:
    if two_files:
        candidate = _cand(_serializer_source(""), "\n", include_signal=False)
        candidate["pkg/helper.py"] = "import io, os, shutil\nfrom pathlib import Path\n" + probe
    else:
        candidate = _cand(
            "import io, os, shutil\nfrom pathlib import Path\n" + _serializer_source(probe),
            "\n",
            include_signal=False,
        )
    assert verdict(candidate).startswith("REFUSED")


@pytest.mark.parametrize(
    "source",
    [b"value = 'null\x00byte'\n", b"value = '\xff'\n"],
    ids=["null-byte", "invalid-utf8"],  # a plain syntax error passes on main (alias_1115)
)
def test_serializer_audit_parse_failures_are_refused(project, source: bytes) -> None:
    base = git(project, "rev-parse", "HEAD")
    target = project / "bad.py"
    target.write_bytes(source)
    git(project, "add", "bad.py")
    git(project, "commit", "-q", "-m", "unparseable candidate")
    candidate_commit = git(project, "rev-parse", "HEAD")

    with pytest.raises(CandidateRejected) as got:
        candidate_sys_path.refuse_new_sys_path_mutation(
            project, base, candidate_commit, ("bad.py",)
        )
    assert got.value.code == "UNREADABLE_CHANGE"

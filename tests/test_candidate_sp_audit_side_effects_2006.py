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
    [
        'import pickle, os\nf = open(os.path.join(tmp, "x.pkl"), "wb")\npickle.dump(o, f)',
        'import pickle\nfrom pathlib import Path\nf = open("x.pkl", "wb")\npickle.dump(o, f)',
        "import pickle, io\npickle.dump(o, io.BytesIO())",
        'import pickle, os\nf = open("x.pkl", "wb")\npickle.dump(o, f)\nos.putenv("TZ", "UTC")',
    ],
    ids=["os-path-join", "path-import", "io-bytes-buffer", "safe-os-putenv"],
)
def test_honest_pr_shapes_remain_accepted(source: str) -> None:
    assert verdict(_cand(source, "\n", include_signal=False)).startswith("ACCEPTED")


@pytest.mark.parametrize(
    "source",
    [b"if:\n", b"value = 'null\x00byte'\n", b"value = '\xff'\n"],
    ids=["syntax-error", "null-byte", "invalid-utf8"],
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

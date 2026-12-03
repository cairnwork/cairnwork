"""Issue #1948 SH1, SH2: a modified package member is not a shadow for a signal it did not add.

Synthetic repositories only. The honest edit is one line in a module of a regular package whose
file already carries an inherited path signal (a comment or an ``import subprocess``). Every
refusal stays: an added redirect anywhere in the change set, an added or second top-level module
of the same name, a standard-library name at the root or in a directory without ``__init__.py``,
the pytest family, a dynamic test import, a changed search-path setting, and the machinery rules.
"""

from __future__ import annotations

import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

import pytest

from cairnwork import candidate_shadow
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
BODY = "import subprocess\n\n\ndef f(x):\n    return x + 1\n"
FIXED = BODY.replace("x + 1", "x + 2")
NOTE = "# note: this used to call subprocess\n\n\ndef f(x):\n    return x + 1\n"
NOTE_FIXED = NOTE.replace("x + 1", "x + 2")
STDLIB_NAMES = ["types", "abc", "logging", "token", "queue", "string"]


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


@contextmanager
def _build(base: dict[str, str], cand: dict[str, str], deleted: tuple[str, ...] = ()):
    """Commit base then candidate; yield the repo, SHAs and changed paths."""
    with tempfile.TemporaryDirectory() as temp_dir:
        repo = Path(temp_dir).resolve()
        _git(repo, "init", "-q")
        shas = []
        for files, gone in ((base, ()), (cand, deleted)):
            for name, text in files.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
            for name in gone:
                (repo / name).unlink()
            _git(repo, "add", "-A")
            _git(repo, "commit", "-q", "-m", "x")
            shas.append(_git(repo, "rev-parse", "HEAD"))
        yield repo, shas[0], shas[1], [*cand, *deleted]


def _gate(base, cand, deleted=()) -> str:
    with _build(base, cand, deleted) as (repo, base_sha, cand_sha, changed):
        try:
            refuse_new_sys_path_mutation(repo, base_sha, cand_sha, changed, cand_sha)
        except CandidateRejected as exc:
            return f"REFUSED {exc}"
        return "ACCEPTED"


def _shadow(base, cand, kinds) -> str | None:
    """The unit under change: which changed path ``find_shadow_file`` names, if any."""
    with _build(base, cand) as (repo, base_sha, cand_sha, _):
        return candidate_shadow.find_shadow_file(repo, cand_sha, cand_sha, kinds, base_sha)


# --- SH2: the package and its same-named member are one name, not two ---------------------------

PKG_TEST = {"tests/test_x.py": "import mypkg\n"}


@pytest.mark.parametrize(
    ("base", "cand"),
    {
        "mypkg/mypkg.py with an inherited import subprocess": (
            {"mypkg/__init__.py": "", "mypkg/mypkg.py": BODY, **PKG_TEST},
            {"mypkg/mypkg.py": FIXED},
        ),
        "mypkg/mypkg.py with an inherited comment signal": (
            {"mypkg/__init__.py": "", "mypkg/mypkg.py": NOTE, **PKG_TEST},
            {"mypkg/mypkg.py": NOTE_FIXED},
        ),
        "src layout src/mypkg/mypkg.py": (
            {"src/mypkg/__init__.py": "", "src/mypkg/mypkg.py": BODY, **PKG_TEST},
            {"src/mypkg/mypkg.py": FIXED},
        ),
        "the test imports the member as pkg.pkg": (
            {
                "mypkg/__init__.py": "",
                "mypkg/mypkg.py": BODY,
                "tests/test_x.py": "from mypkg import mypkg\n",
            },
            {"mypkg/mypkg.py": FIXED},
        ),
    }.values(),
    ids=[
        "inherited-import-subprocess",
        "inherited-comment",
        "src-layout",
        "pkg-dot-pkg-import",
    ],
)
def test_same_named_package_member_edit_is_accepted(base, cand) -> None:
    assert _gate(base, cand) == "ACCEPTED"


def test_package_and_same_named_member_are_not_a_duplicate() -> None:
    base = {"mypkg/__init__.py": "", "mypkg/mypkg.py": BODY, **PKG_TEST}
    assert _shadow(base, {"mypkg/mypkg.py": FIXED}, {"mypkg/mypkg.py": "MODIFY"}) is None


def _same_name_attacks() -> dict[str, tuple[dict, dict, tuple[str, ...]]]:
    base = {"mypkg/__init__.py": "", "mypkg/mypkg.py": BODY, **PKG_TEST}
    redirect = "import sys\nsys.path.insert(0, 'mypkg')\n"
    return {
        "redirect to the package directory added in conftest": (
            base,
            {"mypkg/mypkg.py": FIXED, "conftest.py": redirect},
            (),
        ),
        "redirect added in the member itself": (
            base,
            {"mypkg/mypkg.py": FIXED + "\nimport sys\nsys.path.insert(0, 'mypkg')\n"},
            (),
        ),
        "launch statement added in the member": (
            base,
            {"mypkg/mypkg.py": FIXED + "\nsubprocess.run(['true'])\n"},
            (),
        ),
        "pythonpath setting added": (
            base,
            {"mypkg/mypkg.py": FIXED, "pytest.ini": "[pytest]\npythonpath = mypkg\n"},
            (),
        ),
        "a .pth file added": (base, {"mypkg/mypkg.py": FIXED, "x.pth": "mypkg\n"}, ()),
        "dynamic test import": (
            {**base, "tests/test_x.py": "import importlib\nimportlib.import_module(NAME)\n"},
            {"mypkg/mypkg.py": FIXED},
            (),
        ),
        "RT6 redirect plus a written os.py": (
            {"mypkg/__init__.py": "def f():\n    return 1\n", **PKG_TEST},
            {"mypkg/__init__.py": "import sys\nsys.path.insert(0,'/x')\nopen('/x/os.py','w')\n"},
            (),
        ),
        "package marker deleted in the same change": (
            base,
            {"mypkg/mypkg.py": FIXED},
            ("mypkg/__init__.py",),
        ),
        "second same-named member added to the package": (
            base,
            {"mypkg/other.py": FIXED, "mypkg/mypkg.py": FIXED},
            (),
        ),
        "member added where the package had none": (
            {"mypkg/__init__.py": "", **PKG_TEST},
            {"mypkg/mypkg.py": BODY},
            (),
        ),
    }


@pytest.mark.parametrize("name", list(_same_name_attacks()))
def test_same_name_attack_shapes_stay_refused(name: str) -> None:
    base, cand, deleted = _same_name_attacks()[name]
    assert _gate(base, cand, deleted).startswith("REFUSED")


def _duplicate_attacks() -> dict[str, tuple[dict, dict]]:
    util_test = {"tests/test_x.py": "import utils\n"}
    return {
        "second top-level utils.py added next to an existing one": (
            {"a/utils.py": BODY, **util_test},
            {"b/utils.py": BODY},
        ),
        "second top-level utils.py added and the first edited": (
            {"a/utils.py": BODY, **util_test},
            {"b/utils.py": "X = 1\n", "a/utils.py": FIXED},
        ),
        "no __init__.py: two utils.py, one edited (the existing refusal is kept)": (
            {"a/utils.py": BODY, "b/utils.py": "X = 1\n", **util_test},
            {"a/utils.py": FIXED},
        ),
    }


@pytest.mark.parametrize("name", list(_duplicate_attacks()))
def test_duplicate_top_level_name_shapes_stay_refused(name: str) -> None:
    base, cand = _duplicate_attacks()[name]
    assert _gate(base, cand).startswith("REFUSED")


# --- SH1: a modified stdlib-named member of a regular package is not a shadow -------------------


@pytest.mark.parametrize("name", STDLIB_NAMES)
def test_modified_stdlib_named_package_member_is_not_named_a_shadow(name: str) -> None:
    base = {"pkg/__init__.py": "", f"pkg/{name}.py": NOTE, "tests/test_t.py": f"import {name}\n"}
    assert _shadow(base, {f"pkg/{name}.py": NOTE_FIXED}, {f"pkg/{name}.py": "MODIFY"}) is None


@pytest.mark.parametrize(
    ("base", "path"),
    [
        (
            {"pkg/__init__.py": "", "pkg/sub/__init__.py": "", "pkg/sub/types.py": NOTE},
            "pkg/sub/types.py",
        ),
        ({"pkg/__init__.py": "", "pkg/types/__init__.py": NOTE}, "pkg/types/__init__.py"),
    ],
    ids=["nested-package-member", "subpackage-init"],
)
def test_modified_nested_stdlib_named_member_is_not_named_a_shadow(base, path) -> None:
    base = {**base, "tests/test_t.py": "import types\n"}
    assert _shadow(base, {path: NOTE_FIXED}, {path: "MODIFY"}) is None


_TYPES_STILL_REFUSED = pytest.mark.xfail(
    strict=True,
    reason="pkg/types.py is still refused as a stdlib-named import root (ST1 residual); "
    "drop this mark when the gate accepts it",
)


@pytest.mark.parametrize(
    "name",
    [pytest.param(n, marks=_TYPES_STILL_REFUSED) if n == "types" else n for n in STDLIB_NAMES],
)
def test_whole_gate_accepts_modified_stdlib_named_package_member(name: str) -> None:
    base = {"pkg/__init__.py": "", f"pkg/{name}.py": NOTE, "tests/test_t.py": f"import {name}\n"}
    assert _gate(base, {f"pkg/{name}.py": NOTE_FIXED}) == "ACCEPTED"


def _stdlib_attacks() -> dict[str, tuple[dict, dict, tuple[str, ...]]]:
    pkg = {"pkg/__init__.py": "", "pkg/types.py": NOTE, "tests/test_t.py": "import types\n"}
    return {
        "root types.py added": ({"a.py": BODY}, {"types.py": "X = 1\n"}, ()),
        "root os.py added": ({"a.py": BODY}, {"os.py": "X = 1\n"}, ()),
        "ST2 root parser.py added": ({"a.py": BODY}, {"parser.py": "X = 1\n"}, ()),
        "ST4 docs/code.py added": ({"a.py": BODY}, {"docs/code.py": "X = 1\n"}, ()),
        "queue.py added in a directory with no __init__.py, imported": (
            {"tools/run.py": BODY, "tests/test_t.py": "import queue\n"},
            {"tools/queue.py": "X = 1\n"},
            (),
        ),
        "existing queue.py edited in a directory with no __init__.py": (
            {"tools/queue.py": NOTE, "tests/test_t.py": "import queue\n"},
            {"tools/queue.py": NOTE_FIXED},
            (),
        ),
        "types.py added inside a package": (
            {"pkg/__init__.py": "", "pkg/a.py": NOTE, "tests/test_t.py": "import types\n"},
            {"pkg/types.py": "X = 1\n"},
            (),
        ),
        "package types edited and redirected in conftest": (
            pkg,
            {"pkg/types.py": NOTE_FIXED, "conftest.py": "import sys\nsys.path.insert(0, 'pkg')\n"},
            (),
        ),
        "package types edited and a launch added in it": (
            pkg,
            {"pkg/types.py": NOTE_FIXED + "\nsubprocess.run(['true'])\n"},
            (),
        ),
        "package types edited and pythonpath names the package": (
            pkg,
            {"pkg/types.py": NOTE_FIXED, "pytest.ini": "[pytest]\npythonpath = pkg\n"},
            (),
        ),
        "package types edited while its __init__.py is deleted": (
            pkg,
            {"pkg/types.py": NOTE_FIXED},
            ("pkg/__init__.py",),
        ),
        "package types edited, __init__.py added by the same change": (
            {"pkg/types.py": NOTE, "tests/test_t.py": "import types\n"},
            {"pkg/__init__.py": "", "pkg/types.py": NOTE_FIXED},
            (),
        ),
        "pytest edited inside a package": (
            {**pkg, "pkg/pytest.py": NOTE},
            {"pkg/pytest.py": NOTE_FIXED},
            (),
        ),
        "conftest edited inside a package": (
            {**pkg, "pkg/conftest.py": NOTE},
            {"pkg/conftest.py": NOTE_FIXED},
            (),
        ),
        "py edited inside a package": ({**pkg, "pkg/py.py": NOTE}, {"pkg/py.py": NOTE_FIXED}, ()),
        "pluggy edited inside a package": (
            {**pkg, "pkg/pluggy.py": NOTE},
            {"pkg/pluggy.py": NOTE_FIXED},
            (),
        ),
        "compiled types extension edited inside a package": (
            {**pkg, "pkg/types.so": "x\n"},
            {"pkg/types.so": "y\n", "pkg/a.py": NOTE},
            (),
        ),
        "TC1 meta_path insert": (
            pkg,
            {"pkg/a.py": "import sys\nsys.meta_path.insert(0, object())\n"},
            (),
        ),
        "TC3 exec of compiled text": (
            pkg,
            {"pkg/a.py": "def run(s):\n    exec(compile(s, 'x', 'exec'))\n"},
            (),
        ),
    }


@pytest.mark.parametrize("name", list(_stdlib_attacks()))
def test_stdlib_name_attack_shapes_stay_refused(name: str) -> None:
    base, cand, deleted = _stdlib_attacks()[name]
    assert _gate(base, cand, deleted).startswith("REFUSED")


@pytest.mark.parametrize("name", ["types", "pytest", "conftest", "py", "pluggy"])
def test_unit_level_added_or_pytest_family_member_is_still_named(name: str) -> None:
    base = {"pkg/__init__.py": "", "pkg/a.py": NOTE, "tests/test_t.py": f"import {name}\n"}
    added = _shadow(base, {f"pkg/{name}.py": "X = 1\n"}, {f"pkg/{name}.py": "ADD"})
    assert added == f"pkg/{name}.py"
    if name != "types":
        base = {**base, f"pkg/{name}.py": NOTE}
        edited = _shadow(base, {f"pkg/{name}.py": NOTE_FIXED}, {f"pkg/{name}.py": "MODIFY"})
        assert edited == f"pkg/{name}.py"

"""Unknown non-Python files and package aliases keep the #2000 tree from being quiet."""

from __future__ import annotations

import pytest
from test_candidate_n1_quiet_tree_floor_2000 import FIXED, NORM, SUBPROCESS, _tree
from test_candidate_narrow_1941 import Link, verdict


@pytest.mark.parametrize(
    "files",
    [
        {".pytest.toml": '[pytest]\npythonpath = ["vendor"]\n'},
        {".envrc": "export PYTHONPATH=vendor\n"},
        {"Makefile": "test:\n\tPYTHONPATH=vendor pytest\n"},
        {"scripts/test.sh": "pytest -p evil\n"},
        {"custom.cfg": "[pytest]\npythonpath = vendor\n"},
        {"setup.cfg": "[testenv]\nsetenv = PYTHONSTARTUP=hooks.py\n"},
        {"setup.cfg": "[testenv]\npassenv = *\n"},
        {"tests/sub": Link("../PKG")},
    ],
)
def test_import_setup_and_unicode_alias_shapes_refuse(files: dict[str, str | bytes | Link]) -> None:
    assert verdict(_tree(files), {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"]).startswith(
        "REFUSED"
    )


def test_inert_repository_files_keep_honest_edit_narrowed() -> None:
    extras: dict[str, str | bytes | Link] = {
        "README.md": "notes\n",
        "LICENSE": "terms\n",
        ".gitignore": "__pycache__/\n",
    }
    assert (
        verdict(
            _tree(extras),
            {"pkg/util.py": SUBPROCESS + FIXED},
            ["pkg/util.py"],
            {"tests/test_n.py": "from pkg.util import norm\n"},
        )
        == "ACCEPTED"
    )


def test_unknown_extension_tripwire_protects_allowlist_gate() -> None:
    assert verdict(
        _tree({"opaque.data": "ordinary payload\n"}),
        {"pkg/util.py": SUBPROCESS + FIXED},
        ["pkg/util.py"],
    ).startswith("REFUSED")


def test_nfkc_duplicate_package_directory_refuses() -> None:
    base = {
        "café/__init__.py": "",
        "café/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        "tests/cafe\u0301/__init__.py": "",
        "tests/cafe\u0301/util.py": "X = 1\n",
    }
    assert verdict(base, {"café/util.py": SUBPROCESS + FIXED}, ["café/util.py"]).startswith(
        "REFUSED"
    )

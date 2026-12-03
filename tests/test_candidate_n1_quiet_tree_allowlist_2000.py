"""Unread non-Python files are ignored; symlink and package aliases stay unsafe (#2000)."""

from __future__ import annotations

import pytest
from test_candidate_n1_quiet_tree_floor_2000 import FIXED, NORM, SUBPROCESS, _tree
from test_candidate_narrow_1941 import Link, verdict


@pytest.mark.parametrize(
    "files",
    [
        pytest.param({".envrc": "export PYTHONPATH=vendor\n"}, id=".envrc"),
        pytest.param({"Makefile": "test:\n\tPYTHONPATH=vendor pytest\n"}, id="Makefile"),
        pytest.param({"scripts/test.sh": "pytest -p evil\n"}, id="scripts/test.sh"),
        pytest.param({"custom.cfg": "[pytest]\npythonpath = vendor\n"}, id="custom.cfg"),
        pytest.param({"setup.cfg": "[testenv]\nsetenv = PYTHONSTARTUP=hooks.py\n"}, id="setup.cfg"),
        pytest.param({"tests/sub": Link("../PKG")}, id="symlink"),
    ],
)
def test_unread_files_accept_and_symlinks_refuse(files: dict[str, str | bytes | Link]) -> None:
    """Each case adds only its named .envrc, Makefile, script, custom.cfg, setup.cfg, or link."""
    result = verdict(_tree(files), {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"])
    assert result.startswith("REFUSED") if "tests/sub" in files else result == "ACCEPTED"


def test_verifier_retained_pythonpath_refuses() -> None:
    """Only .pytest.toml differs; base_settings retains its in-checkout pythonpath."""
    assert verdict(
        _tree({".pytest.toml": '[pytest]\npythonpath = ["vendor"]\n'}),
        {"pkg/util.py": SUBPROCESS + FIXED},
        ["pkg/util.py"],
    ).startswith("REFUSED")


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


def test_unknown_extension_is_outside_verifier_read_surface() -> None:
    """Only opaque.data differs; the verifier never opens arbitrary data files."""
    assert (
        verdict(
            _tree({"opaque.data": "ordinary payload\n"}),
            {"pkg/util.py": SUBPROCESS + FIXED},
            ["pkg/util.py"],
        )
        == "ACCEPTED"
    )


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

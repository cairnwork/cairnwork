"""Issue #1941 narrowing G5 (cairnwork#1941, R8): a candidate that only adds
``from importlib.metadata import version`` (or ``PackageNotFoundError``, or both, with a safe
asname) and uses it is not import machinery. Every other shape of that import stays hot.

Must-pass shapes are honest version reads. Must-block shapes are the bypass families in the R8
design (alias imports, star, other names, sensitive asnames, relative, backport, string exec,
allowed plus another machinery statement). Synthetic repos only; no task content."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from cairnwork.candidate_alias import alias_machinery_changed
from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
HEADER = "import os\nimport stat\n\n"
SIGNAL_CLASS = "def go():\n    os.system('true')\n"  # a launch: a redirect signal (as in R7)
NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
TEST_N = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
BASE = {"pkg/util.py": HEADER + SIGNAL_CLASS + "\n" + NORM}
USE = "\nVERSION = version('pkg')\n"
USE_TRY = "\ntry:\n    VERSION = version('pkg')\nexcept PackageNotFoundError:\n    VERSION = None\n"


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _write(repo: Path, files: Mapping[str, str]) -> None:
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        target.write_text(text)


def verdict(cand: Mapping[str, str], base: Mapping[str, str] = BASE) -> str:
    """Build base, candidate and test commits, run the check, return ACCEPTED or the reason."""
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    _write(repo, {"pkg/__init__.py": "", **base})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "cand")
    cand_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"tests/test_n.py": TEST_N})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_sha = _git(repo, "rev-parse", "HEAD")
    own = [k for k in cand if k.endswith(".py")]
    try:
        refuse_new_sys_path_mutation(repo, base_sha, cand_sha, own, test_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


def _cand(stmt: str, tail: str = USE, *, include_signal: bool = True) -> dict[str, str]:
    """The base file with one statement added after the header, plus a use of the names."""
    signal = SIGNAL_CLASS + "\n" if include_signal else ""
    return {"pkg/util.py": HEADER + stmt + "\n" + signal + NORM + tail}


# --- must-pass: the G5 shapes (AC-G5) ------------------------------------------------------------


def test_g5_pass_version() -> None:
    assert verdict(_cand("from importlib.metadata import version")) == "ACCEPTED"


def test_g5_pass_package_not_found_error() -> None:
    stmt = "from importlib.metadata import PackageNotFoundError"
    assert verdict(_cand(stmt, USE_TRY)) == "ACCEPTED"


def test_g5_pass_both_names() -> None:
    stmt = "from importlib.metadata import version, PackageNotFoundError"
    assert verdict(_cand(stmt, USE_TRY)) == "ACCEPTED"


def test_g5_pass_safe_asname() -> None:
    stmt = "from importlib.metadata import version as pkg_version"
    assert verdict(_cand(stmt, "\nVERSION = pkg_version('pkg')\n")) == "ACCEPTED"


PASS_SHAPES = [
    "from importlib.metadata import version",
    "from importlib.metadata import PackageNotFoundError",
    "from importlib.metadata import version, PackageNotFoundError",
    "from importlib.metadata import version as pkg_version",
]


# --- must-block: alias imports bind the module or importlib itself -------------------------------


@pytest.mark.parametrize(
    "stmt",
    [
        "from importlib import metadata",
        "import importlib.metadata",
        "import importlib.metadata as m",
    ],
)
def test_g5_block_alias_imports(stmt: str) -> None:
    assert verdict(_cand(stmt, "\nVERSION = 1\n")).startswith("REFUSED")


# --- must-block: star import --------------------------------------------------------------------


def test_g5_block_star_import() -> None:
    assert verdict(_cand("from importlib.metadata import *")).startswith("REFUSED")


# --- must-block: other names load code or reach files -------------------------------------------


@pytest.mark.parametrize(
    "stmt",
    [
        "from importlib.metadata import entry_points",
        "from importlib.metadata import distribution",
        "from importlib.metadata import files, version",
    ],
)
def test_g5_block_other_names(stmt: str) -> None:
    assert verdict(_cand(stmt, "\nVERSION = 1\n")).startswith("REFUSED")


# --- must-block: sensitive asnames rebind the name to machinery ----------------------------------


@pytest.mark.parametrize(
    "asname",
    ["import_module", "importlib", "sys", "_v", "__import__", "getattr"],
)
def test_g5_block_sensitive_asname(asname: str) -> None:
    stmt = f"from importlib.metadata import version as {asname}"
    assert verdict(_cand(stmt, "\nVERSION = 1\n")).startswith("REFUSED")


# --- must-block: relative and backport packages -------------------------------------------------


def test_g5_block_relative_import() -> None:
    stmt = "from .importlib.metadata import version"
    assert verdict(_cand(stmt, "\nVERSION = 1\n")).startswith("REFUSED")


def test_g5_block_backport_package() -> None:
    stmt = "from importlib_metadata import version"
    assert verdict(_cand(stmt)).startswith("REFUSED")


# --- must-block: the same line inside a string that is executed ----------------------------------


def test_g5_block_string_line_then_exec() -> None:
    tail = '\nx = "from importlib.metadata import version"\nexec(x)\n'
    assert verdict(_cand("", tail)).startswith("REFUSED")


# --- must-block: allowed import plus another machinery statement in the same file ---------------


def test_g5_block_allowed_import_plus_machinery_statement() -> None:
    tail = USE + "\nimport sys\nsys.modules['pkg.evil'] = None\n"
    assert verdict(_cand("from importlib.metadata import version", tail)).startswith("REFUSED")


@pytest.mark.parametrize(
    "tail",
    [
        "\nimport sys\nsys.path.insert(0, 'x')\n",
        "\nimport sys\nsys.path.append(version('pkg'))\n",
        "\nfrom sys import path\npath.insert(0, 'x')\n",
        "\nimport sys\n",
    ],
)
def test_g5_block_other_sys_path_statements(tail: str) -> None:
    cand = _cand("from importlib.metadata import version", tail + USE)
    assert verdict(cand).startswith("REFUSED")


@pytest.mark.parametrize("asname", ["sys_path", "path", "modules", "os", "open", "find_spec"])
def test_g5_block_hot_asnames(asname: str) -> None:
    stmt = f"from importlib.metadata import version as {asname}"
    assert verdict(_cand(stmt, f"\nVALUE = {asname}\n")).startswith("REFUSED")


# --- alias_machinery_changed agrees with the statement rule on the allowed shapes ---------------


@pytest.mark.parametrize("stmt", PASS_SHAPES)
def test_g5_alias_consistent_with_statement_rule(stmt: str) -> None:
    src = (HEADER + stmt + "\n" + SIGNAL_CLASS + "\n" + NORM + USE).encode()
    assert alias_machinery_changed(None, src) is False
    assert verdict(_cand(stmt)) == "ACCEPTED"

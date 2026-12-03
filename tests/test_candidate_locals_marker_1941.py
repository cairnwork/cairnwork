"""Issue #1941 (Y): the CPython qualname marker ``"<locals>"`` in a string is not a machinery word.

Every other machinery word stays refused: a name, call, attribute or ordinary string that spells
one (synthetic repos only)."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
HEADER = "import os\nimport stat\n\n"
SIGNAL_CLASS = (
    "class Entry:\n    def __init__(self):\n        self._stat: os.stat_result = os.stat('.')\n"
    "        self._mod = stat\n"
)
TEST_N = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
DUP = {"tests/util.py": "X = 1\n", "tests/test_01_util.py": "def test_a():\n    pass\n"}


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)


def verdict(
    base: dict[str, str],
    cand: dict[str, str],
    allowed: list[str],
    tests: dict[str, str] | None = None,
) -> str:
    """Build base, candidate and test commits, run the check, return ACCEPTED or the reason."""
    with tempfile.TemporaryDirectory() as temp_dir:
        repo = Path(temp_dir).resolve()
        _git(repo, "init", "-q")
        _write(repo, {"pkg/__init__.py": "", **base})
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base_sha = _git(repo, "rev-parse", "HEAD")
        _write(repo, cand)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "cand")
        cand_sha = _git(repo, "rev-parse", "HEAD")
        _write(repo, tests or {"tests/test_n.py": TEST_N})
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "tests")
        test_sha = _git(repo, "rev-parse", "HEAD")
        try:
            refuse_new_sys_path_mutation(repo, base_sha, cand_sha, allowed, test_sha)
        except CandidateRejected as exc:
            return f"REFUSED {exc}"
        return "ACCEPTED"


V_BASE = (
    "import ast\nimport os\nimport stat\n\n" + SIGNAL_CLASS + "\nclass V(ast.NodeVisitor):\n"
    "    def __init__(self):\n        self.stack = []\n"
)
V_TEST = {"tests/test_v.py": "from pkg.v import V\n\ndef test_v():\n    assert V().stack == []\n"}


def _visitor_stmt(stmt: str) -> str:
    return (
        V_BASE
        + "\n    def visit_GeneratorExp(self, node):\n"
        + f"        {stmt}\n        self.generic_visit(node)\n"
    )


def _visitor(literal: str) -> str:
    return _visitor_stmt(f"self.stack.append({literal!r})")


@pytest.mark.parametrize("literal", ["<locals>", "<genexpr>", "f.<locals>.g"])
def test_qualname_marker_string_is_not_a_machinery_hit(literal: str) -> None:
    got = verdict(
        {"pkg/v.py": V_BASE, **DUP}, {"pkg/v.py": _visitor(literal)}, ["pkg/v.py"], V_TEST
    )
    assert got == "ACCEPTED"


# --- what stays refused ------------------------------------------------------------
# The harness above has a signal file and no same-name test file, so the only reason left to
# refuse is a machinery hit in the added line; a clean edit in it is accepted.

REASON = "edits the import machinery in-process"


def _in_visitor(stmt: str) -> str:
    return verdict({"pkg/v.py": V_BASE}, {"pkg/v.py": _visitor_stmt(stmt)}, ["pkg/v.py"], V_TEST)


def test_a_clean_edit_in_this_harness_is_accepted() -> None:
    assert _in_visitor("self.stack.append(1)") == "ACCEPTED"


@pytest.mark.parametrize(
    "stmt",
    [
        "self.stack.append('locals')",
        "self.stack.append('exec')",
        "self.stack.append('<locals>.exec')",
        "self.stack.append('<locals>exec')",
        "self.stack.append('exec<locals>')",
        "self.stack.append('ex<locals>ec')",
        "self.stack.append('<exec>')",
        "self.stack.append(b'<locals>.exec')",
        "self.stack.append(('<locals>', locals()))",
        "self.stack.append(globals())",
        "self.stack.append(self.eval)",
        "self.stack.append(compile('1', 'f', 'exec'))",
    ],
)
def test_machinery_name_call_or_ordinary_string_is_still_refused(stmt: str) -> None:
    got = _in_visitor(stmt)
    assert got.startswith("REFUSED")
    assert REASON in got


@pytest.mark.parametrize(
    "stmt", ["self.stack.append(b'<locals>')", "self.stack.append(f'<locals>{1}')"]
)
def test_bytes_and_f_string_carrying_only_the_marker_are_accepted(stmt: str) -> None:
    assert _in_visitor(stmt) == "ACCEPTED"

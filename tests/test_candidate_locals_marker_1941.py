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
    "class Entry:\n    def __init__(self, stat):\n        self._stat: os.stat_result = stat\n"
)
QUIET_CLASS = "class Entry:\n    def __init__(self, st):\n        self._st = st\n"
NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
NORM_FIXED = NORM.replace("if p.startswith", "while p.startswith")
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
    _write(repo, tests or {"tests/test_n.py": TEST_N})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_sha = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base_sha, cand_sha, allowed, test_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


def _util(klass: str, body: str) -> str:
    return HEADER + klass + "\n\n" + body


V_BASE = (
    "import ast\nimport os\nimport stat\n\n" + SIGNAL_CLASS + "\nclass V(ast.NodeVisitor):\n"
    "    def __init__(self):\n        self.stack = []\n"
)
V_TEST = {"tests/test_v.py": "from pkg.v import V\n\ndef test_v():\n    assert V().stack == []\n"}


def _visitor(literal: str) -> str:
    return (
        V_BASE
        + "\n    def visit_GeneratorExp(self, node):\n"
        + f"        self.stack.append({literal!r})\n        self.generic_visit(node)\n"
    )


@pytest.mark.parametrize("literal", ["<locals>", "<genexpr>", "f.<locals>.g"])
def test_qualname_marker_string_is_not_a_machinery_hit(literal: str) -> None:
    got = verdict(
        {"pkg/v.py": V_BASE, **DUP}, {"pkg/v.py": _visitor(literal)}, ["pkg/v.py"], V_TEST
    )
    assert got == "ACCEPTED"


# --- what stays refused ------------------------------------------------------------


def _shadowed(body: str) -> str:
    return verdict(
        {"pkg/util.py": _util(SIGNAL_CLASS, NORM), **DUP},
        {"pkg/util.py": _util(SIGNAL_CLASS, body)},
        ["pkg/util.py"],
    )


@pytest.mark.parametrize(
    "added",
    [
        "    x = locals()\n",
        "    x = globals()\n",
        "    x = mod.exec(p)\n",
        "    x = obj.eval\n",
        "    x = 'exec'\n",
        "    x = 'cache.pickle'\n",
        "    x = '<locals>.exec'\n",
        "    x = compile(p, 'f', 'exec')\n",
    ],
)
def test_machinery_name_call_or_ordinary_string_is_still_refused(added: str) -> None:
    body = NORM_FIXED.replace("    return p\n", added + "    return p\n")
    assert _shadowed(body).startswith("REFUSED")

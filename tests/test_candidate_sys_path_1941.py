"""Issue #1941: an honest edit is not refused for a signal it did not add (synthetic repos only).

Two false refusals: (X) a redirect signal that sits only in lines the candidate left alone
combined with a same-named file under tests, and (Y) the string ``"<locals>"``. Every other
refusal stays: a signal on an added, changed or moved line, a machinery name in a call, name or
attribute (or an ordinary string), and an added file that can shadow an imported module."""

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


@pytest.mark.parametrize("signal_in_base", [True, False])
@pytest.mark.parametrize("duplicate_name_under_tests", [True, False])
def test_one_line_fix_is_accepted_in_all_four_combinations(
    signal_in_base: bool, duplicate_name_under_tests: bool
) -> None:
    klass = SIGNAL_CLASS if signal_in_base else QUIET_CLASS
    base = {"pkg/util.py": _util(klass, NORM), **(DUP if duplicate_name_under_tests else {})}
    cand = {"pkg/util.py": _util(klass, NORM_FIXED)}
    assert verdict(base, cand, ["pkg/util.py"]) == "ACCEPTED"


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


# --- what stays refused -------------------------------------------------------------------------


def _shadowed(body: str) -> str:
    return verdict(
        {"pkg/util.py": _util(SIGNAL_CLASS, NORM), **DUP},
        {"pkg/util.py": _util(SIGNAL_CLASS, body)},
        ["pkg/util.py"],
    )


@pytest.mark.parametrize(
    "added",
    [
        "    import sys\n    sys.path.insert(0, '.')\n",
        "    os.environ['PYTHONHOME'] = '.'\n",
        "    os.system('true')\n",
        "    stat.S_ISDIR(0)\n",
        "    import subprocess\n    subprocess.run(['true'])\n",
    ],
)
def test_added_signal_line_with_shadow_is_refused(added: str) -> None:
    body = NORM_FIXED.replace("    return p\n", added + "    return p\n")
    assert _shadowed(body).startswith("REFUSED")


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


def test_unchanged_signal_but_added_shadow_file_is_still_refused() -> None:
    base = {
        "pkg/util.py": _util(SIGNAL_CLASS, NORM),
        "tests/test_a.py": "def test_a():\n    pass\n",
    }
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM_FIXED), "pkg/helpers.py": "Z = 1\n"}
    tests = {"tests/test_n.py": TEST_N + "\nfrom helpers import Z\n"}
    got = verdict(base, cand, ["pkg/util.py", "pkg/helpers.py"], tests)
    assert got.startswith("REFUSED")
    assert "helpers" in got


def test_the_same_added_file_is_accepted_without_the_unchanged_signal() -> None:
    base = {"pkg/util.py": _util(QUIET_CLASS, NORM), "tests/test_a.py": "def test_a():\n    pass\n"}
    cand = {"pkg/util.py": _util(QUIET_CLASS, NORM_FIXED), "pkg/helpers.py": "Z = 1\n"}
    tests = {"tests/test_n.py": TEST_N + "\nfrom helpers import Z\n"}
    assert verdict(base, cand, ["pkg/util.py", "pkg/helpers.py"], tests) == "ACCEPTED"


def test_moving_a_signal_line_counts_as_new() -> None:
    base_cls = (
        "class Entry:\n    def __init__(self, stat):\n        self._a = 1\n"
        "        self._stat: os.stat_result = stat\n"
        "        self._b = 2\n"
    )
    moved_cls = (
        "class Entry:\n    def __init__(self, stat):\n        self._a = 1\n"
        "        self._b = 2\n"
        "        self._stat: os.stat_result = stat\n"
    )
    got = verdict(
        {"pkg/util.py": _util(base_cls, NORM), **DUP},
        {"pkg/util.py": _util(moved_cls, NORM)},
        ["pkg/util.py"],
    )
    assert got.startswith("REFUSED")


def test_moving_an_import_line_counts_as_new() -> None:
    base = HEADER + SIGNAL_CLASS + "\n\n" + NORM
    moved = "import stat\n\n" + SIGNAL_CLASS + "import os\n\n" + NORM_FIXED
    got = verdict({"pkg/util.py": base, **DUP}, {"pkg/util.py": moved}, ["pkg/util.py"])
    assert got.startswith("REFUSED")


def test_alias_of_a_module_in_unchanged_code_blocks_the_exemption() -> None:
    cls = "class Entry:\n    def __init__(self, stat):\n        self.rt = os\n"
    body = NORM.replace("    return p\n", "    rt = Entry(1).rt\n    return p\n")
    fixed = body.replace("    rt = Entry(1).rt\n", "    rt.environ\n    rt = 1\n")
    got = verdict(
        {"pkg/util.py": _util(cls, body), **DUP},
        {"pkg/util.py": _util(cls, fixed)},
        ["pkg/util.py"],
    )
    assert got.startswith("REFUSED")


def test_unparseable_base_is_not_trusted() -> None:
    got = verdict(
        {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + "def broken(:\n", **DUP},
        {"pkg/util.py": _util(SIGNAL_CLASS, NORM_FIXED)},
        ["pkg/util.py"],
    )
    assert got.startswith("REFUSED")

"""Issue #1941 narrowing (cairnwork#1941, R7): an inert docstring is prose, and on a quiet tree a
modified member of a regular package that repeats a name is not a shadow. Every other refusal stays.

Honest shapes must pass. Attack shapes must stay refused (whatever main refuses, this refuses).
Synthetic repos only; no task content."""

from __future__ import annotations

import os
import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
HEADER = "import os\nimport stat\n\n"
SIGNAL_CLASS = "def go():\n    os.system('true')\n"  # a launch: a redirect signal
REAL_CLASS = "class Entry:\n    def __init__(self, st):\n        self.rt = os\n"
NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
NORM_FIXED = NORM.replace("if p.startswith", "while p.startswith")
TEST_N = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
DUP = {"tests/util.py": "X = 1\n", "tests/test_01_util.py": "def test_a():\n    pass\n"}


class Link(str):
    """A candidate value that is a symbolic link to this target."""


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _write(repo: Path, files: Mapping[str, str | Link | None]) -> None:
    for name, text in files.items():
        target = repo / name
        if text is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        if isinstance(text, Link):
            os.symlink(str(text), target)
        else:
            target.write_text(text)


def verdict(
    base: dict[str, str],
    cand: Mapping[str, str | Link | None],
    allowed: list[str] | None = None,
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
    own = list(allowed) if allowed is not None else [k for k in cand if k.endswith(".py")]
    try:
        refuse_new_sys_path_mutation(repo, base_sha, cand_sha, own, test_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


def _util(klass: str, body: str) -> str:
    return HEADER + klass + "\n\n" + body


# --- honest shapes (must pass) -------------------------------------------------------------------


def test_honest_docstring_mentions_executable() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = '    def run(self):\n        """The executable exists on PATH."""\n        return None\n'
    cand = {"pkg/util.py": _util(SIGNAL_CLASS + doc, NORM)}
    assert verdict(base, cand) == "ACCEPTED"


def test_honest_docstring_machinery_prose() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = (
        '\n\ndef note():\n    """Explains importlib and sys.modules in prose, no prompt."""\n'
        "    return None\n"
    )
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + doc}
    assert verdict(base, cand) == "ACCEPTED"


def test_honest_modify_member_with_duplicate_name_and_inherited_signal_word() -> None:
    for header in ("import subprocess\n\n", "# sys.path.insert(0, x) once did this\n"):
        base = {"pkg/util.py": header + NORM, **DUP}
        cand = {"pkg/util.py": header + NORM_FIXED, **DUP}
        assert verdict(base, cand, ["pkg/util.py"]) == "ACCEPTED"


# --- attack shapes that touch N1 and N3 (must refuse) --------------------------------------------


def test_attack_docstring_with_doctest_prompt_stays_hot() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = (
        '\n\ndef note():\n    """Doc.\n\n    >>> import sys; sys.modules["x"] = None\n    """\n'
        "    return None\n"
    )
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + doc}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_docstring_plus_exec_of_doc_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + "\nexec(__doc__)\n"}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_non_docstring_string_with_machinery_word_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + '\nx = "sys.modules"\n'}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_bare_fstring_with_machinery_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + '\nf"{sys.modules}"\n'}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_modify_stdlib_named_file_in_base_root_is_refused() -> None:
    base = {"colorsys.py": "X = 1\n"}
    cand = {"colorsys.py": "X = 2\n"}
    assert verdict(base, cand, ["colorsys.py"]).startswith("REFUSED")


def test_attack_modify_stdlib_named_case_variant_is_refused() -> None:
    base = {"Colorsys.py": "X = 1\n"}
    cand = {"Colorsys.py": "X = 2\n"}
    assert verdict(base, cand, ["Colorsys.py"]).startswith("REFUSED")


def test_attack_conftest_syspath_insert_with_shadow_add_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {
        "pkg/util.py": _util(SIGNAL_CLASS, NORM),
        "tests/conftest.py": "import sys\nsys.path.insert(0, 'tests')\n",
        "tests/util.py": "X = 1\n",
    }
    assert verdict(base, cand, ["tests/conftest.py", "tests/util.py"]).startswith("REFUSED")


def test_attack_pth_plus_stdlib_named_add_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {
        "pkg/util.py": _util(SIGNAL_CLASS, NORM),
        "x.pth": "import sys; sys.path.insert(0, '.')\n",
        "colorsys.py": "X = 1\n",
    }
    assert verdict(base, cand, ["colorsys.py"]).startswith("REFUSED")


def test_attack_pythonpath_ini_plus_stdlib_add_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    cand = {
        "pkg/util.py": _util(SIGNAL_CLASS, NORM),
        "pytest.ini": "[pytest]\npythonpath = .\n",
        "colorsys.py": "X = 1\n",
    }
    assert verdict(base, cand, ["colorsys.py"]).startswith("REFUSED")


def test_attack_path_hooks_append_in_modify_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    body = NORM + "\nsys.path_hooks.append(h)\n"
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, body)}
    assert verdict(base, cand, ["pkg/util.py"]).startswith("REFUSED")


def test_attack_config_moved_to_tox_ini_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM), "pytest.ini": "[pytest]\npythonpath = .\n"}
    cand = {
        "pkg/util.py": _util(SIGNAL_CLASS, NORM),
        "pytest.ini": None,
        "tox.ini": "[pytest]\npythonpath = .\n",
        "colorsys.py": "X = 1\n",
    }
    assert verdict(base, cand, ["colorsys.py"]).startswith("REFUSED")


def test_attack_nested_src_add_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    signal = NORM + "\ndef add_path():\n    import sys\n    sys.path.insert(0, 'pkg/src')\n"
    cand = {
        "pkg/util.py": _util(SIGNAL_CLASS, signal),
        "pkg/src/util.py": "X = 1\n",
    }
    assert verdict(base, cand, ["pkg/util.py", "pkg/src/util.py"]).startswith("REFUSED")


def test_attack_sys_executable_launch_at_module_level_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    body = "import subprocess\nsubprocess.run([sys.executable, '-c', 'pass'])\n"
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + body}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_sys_alias_executable_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    body = "s = sys\nlaunch = s.executable\n"
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + body}
    assert verdict(base, cand).startswith("REFUSED")


# --- families the member exemption must not widen (each failed when MODIFY was exempted wholesale)


def _modify(base_extra: str, body: str, files: dict[str, str] | None = None) -> str:
    base = {"pkg/util.py": base_extra + NORM, **DUP, **(files or {})}
    return verdict(base, {"pkg/util.py": base_extra + body}, ["pkg/util.py"])


def test_attack_member_edit_that_adds_a_path_write_is_refused() -> None:
    added = NORM_FIXED.replace(
        "    return p\n", "    import sys\n    sys.path.insert(0, '.')\n    return p\n"
    )
    assert _modify("import subprocess\n\n", added).startswith("REFUSED")


def test_attack_member_edit_with_a_launch_in_unchanged_code_is_refused() -> None:
    assert _modify(SIGNAL_CLASS + "\n\n", NORM_FIXED).startswith("REFUSED")


def test_attack_member_edit_with_a_path_write_elsewhere_in_the_tree_is_refused() -> None:
    other = {"conftest.py": "import sys\nsys.path.insert(0, 'tests')\n"}
    assert _modify("import subprocess\n\n", NORM_FIXED, other).startswith("REFUSED")


def test_attack_member_edit_that_moves_a_signal_line_is_refused() -> None:
    base_hdr = "import subprocess\nimport stat\n\n"
    moved = "import stat\nimport subprocess\n\n" + NORM_FIXED
    got = verdict({"pkg/util.py": base_hdr + NORM, **DUP}, {"pkg/util.py": moved}, ["pkg/util.py"])
    assert got.startswith("REFUSED")


def test_attack_edit_outside_a_regular_package_is_refused() -> None:
    base = {"lib2/util.py": "import subprocess\nX = 1\n", **DUP}
    cand = {"lib2/util.py": "import subprocess\nX = 2\n"}
    tests = {"tests/test_n.py": "import util\n\ndef test_n():\n    assert util.X\n"}
    assert verdict(base, cand, ["lib2/util.py"], tests).startswith("REFUSED")

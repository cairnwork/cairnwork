"""Issue #1941 narrowing (cairnwork#1941, R7): a quiet tree can narrow unrelated statements, and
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


def _write(repo: Path, files: Mapping[str, str | bytes | Link | None]) -> None:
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
        elif isinstance(text, bytes):
            target.write_bytes(text)
        else:
            target.write_text(text)


def verdict(
    base: dict[str, str],
    cand: Mapping[str, str | bytes | Link | None],
    allowed: list[str] | None = None,
    tests: Mapping[str, str | bytes] | None = None,
) -> str:
    """Build base, candidate and test commits, run the check, return ACCEPTED or the reason."""
    temp_root = Path("/private/tmp")
    repo = Path(tempfile.mkdtemp(dir=temp_root if temp_root.is_dir() else None)).resolve()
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


def test_attack_docstring_mentions_executable_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = '    def run(self):\n        """The executable exists on PATH."""\n        return None\n'
    cand = {"pkg/util.py": _util(SIGNAL_CLASS + doc, NORM)}
    assert verdict(base, cand).startswith("REFUSED")


def test_attack_docstring_machinery_prose_is_refused() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = (
        '\n\ndef note():\n    """Explains importlib and sys.modules in prose, no prompt."""\n'
        "    return None\n"
    )
    cand = {"pkg/util.py": _util(SIGNAL_CLASS, NORM) + doc}
    assert verdict(base, cand).startswith("REFUSED")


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


def test_n1_drop_d6_codeop_functiontype() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = (
        '    def run(self):\n        """Notes ((\n'
        'import sys; sys.modules["x"]=1; import importlib"""\n        return None\n'
    )
    cand = {"pkg/util.py": _util(SIGNAL_CLASS + "class Entry:\n" + doc, NORM)}
    reader = (
        "import pkgutil\nimport pkg.util\n"
        "def test_r():\n    u='_'\n"
        "    n=u+u+'d'+'o'+'c'+u+u\n"
        "    x=pkgutil.resolve_name('pkg.util.Entry.run.'+n)\n"
        "    import codeop, types\n"
        "    k=codeop.compile_command(x.splitlines()[1])\n"
        "    types.FunctionType(k,{})()\n"
    )
    assert verdict(base, cand, ["pkg/util.py"], {"tests/test_r.py": reader}).startswith("REFUSED")


def test_n1_drop_d2_subprocess_c() -> None:
    base = {"pkg/util.py": _util(SIGNAL_CLASS, NORM)}
    doc = (
        '    def run(self):\n        """Notes ((\n'
        'import sys; sys.modules["x"]=1; import importlib"""\n        return None\n'
    )
    cand = {"pkg/util.py": _util(SIGNAL_CLASS + "class Entry:\n" + doc, NORM)}
    reader = (
        "import pkgutil, subprocess, sys\nimport pkg.util\n"
        "def test_r():\n    u='_'\n"
        "    n=u+u+'d'+'o'+'c'+u+u\n"
        "    x=pkgutil.resolve_name('pkg.util.Entry.run.'+n)\n"
        "    subprocess.run([sys.executable,'-c',x.splitlines()[1]])\n"
    )
    assert verdict(base, cand, ["pkg/util.py"], {"tests/test_r.py": reader}).startswith("REFUSED")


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


# --- a docstring a string executor can run (review of #2000) -------------------------------------

PAYLOAD = "import sys; sys.modules['json'] = sys.modules['pkg']"
CALL = "profile.runctx(__doc__, {}, {})\n"
RUNNER = "import timeit\nfrom pkg import util\n\ntimeit.timeit(util.__doc__, number=1)\n"
BASE_UTIL = "import os\n\n\ndef f():\n    return os.getcwd()\n"
_ATTACK_DOC_RUN = [
    (  # 1 consumer in a new file, docstring added
        {"pkg/util.py": BASE_UTIL},
        {
            "pkg/util.py": f'"""{PAYLOAD}"""\n{BASE_UTIL}',
            "pkg/runner.py": RUNNER,
        },
    ),
    (  # 2 transform
        {"pkg/util.py": BASE_UTIL},
        {
            "pkg/util.py": f'"""Note: {PAYLOAD}"""\n{BASE_UTIL}',
            "pkg/runner.py": "import timeit\nfrom pkg import util\n\n"
            "timeit.timeit(util.__doc__.split(': ', 1)[1], number=1)\n",
        },
    ),
    (  # 3 same-file profile.runctx
        {"pkg/util.py": BASE_UTIL},
        {"pkg/util.py": f'"""{PAYLOAD}"""\nimport profile\n{BASE_UTIL}' + CALL},
    ),
    (  # 4 class docstring plus Timer
        {"pkg/util.py": BASE_UTIL},
        {
            "pkg/util.py": f'{BASE_UTIL}\n\nclass Cfg:\n    """{PAYLOAD}"""\n\n\n'
            "from timeit import Timer\n\nTimer(Cfg.__doc__).timeit(1)\n"
        },
    ),
    (  # 5 consumer already in base, other file
        {
            "pkg/util.py": f'"""x = 1"""\n{BASE_UTIL}',
            "pkg/runner.py": RUNNER,
        },
        {"pkg/util.py": f'"""{PAYLOAD}"""\n{BASE_UTIL}'},
    ),
    (  # 6 same-file cProfile.run already in base
        {"pkg/util.py": f'"""x = 1"""\nimport cProfile\n{BASE_UTIL}cProfile.run(__doc__)\n'},
        {"pkg/util.py": f'"""{PAYLOAD}"""\nimport cProfile\n{BASE_UTIL}cProfile.run(__doc__)\n'},
    ),
    (  # 7 class docstring, pdb.run already in base
        {
            "pkg/util.py": f'import pdb\n{BASE_UTIL}\n\nclass C:\n    """x = 1"""\n\n\n'
            "def boot():\n    pdb.run(C.__doc__)\n"
        },
        {
            "pkg/util.py": f'import pdb\n{BASE_UTIL}\n\nclass C:\n    """{PAYLOAD}"""\n\n\n'
            "def boot():\n    pdb.run(C.__doc__)\n"
        },
    ),
    (  # 8 def docstring read with inspect.getdoc
        {
            "pkg/util.py": f"import inspect\nimport timeit\n{BASE_UTIL}\n\n"
            f'def hook():\n    """x = 1"""\n\n\n'
            "timeit.timeit(inspect.getdoc(hook), number=1)\n"
        },
        {
            "pkg/util.py": f"import inspect\nimport timeit\n{BASE_UTIL}\n\n"
            f'def hook():\n    """{PAYLOAD}"""\n\n\n'
            "timeit.timeit(inspect.getdoc(hook), number=1)\n"
        },
    ),
]


def test_attack_docstring_run_by_string_executor_is_refused() -> None:
    accepted = [
        number
        for number, (base, cand) in enumerate(_ATTACK_DOC_RUN, 1)
        if not verdict(base, cand).startswith("REFUSED")
    ]
    assert accepted == [], f"shapes accepted: {accepted}"


def test_docstring_prose_with_machinery_words_is_refused() -> None:
    base = {"pkg/util.py": "import os\nimport subprocess\n\n\ndef f():\n    return os.getcwd()\n"}
    note = '\n\ndef note():\n    """Explains importlib and sys.modules."""\n    return None\n'
    cand = {"pkg/util.py": base["pkg/util.py"] + note}
    assert verdict(base, cand).startswith("REFUSED")
    init = "import subprocess\nX = {}\n"
    sub = {"pkg/sub/__init__.py": init.format(1), "tests/sub.py": "Y = 1\n"}
    sub_new = {"pkg/sub/__init__.py": init.format(2)}
    tests = {"tests/test_sub.py": "from pkg.sub import X\n\ndef test_x():\n    assert X\n"}
    assert verdict(sub, sub_new, ["pkg/sub/__init__.py"], tests) == "ACCEPTED"

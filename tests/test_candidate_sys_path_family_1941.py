"""Issue #1941: an honest edit is not refused for a signal it did not add (synthetic repos only).

The false refusal: a function parameter named like an imported module is not a module use. Every
other refusal stays: a redirect signal on an added, changed or moved line, a machinery name in a
call, name or attribute (or an ordinary string), a redirect already in the base, and an added file
that can shadow an imported module."""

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
REAL_CLASS = "class Entry:\n    def __init__(self, st):\n        self.rt = os\n"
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


# --- what stays refused -------------------------------------------------------------------------


def _shadowed(body: str) -> str:
    return verdict(
        {"pkg/util.py": _util(REAL_CLASS, NORM), **DUP},
        {"pkg/util.py": _util(REAL_CLASS, body)},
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
        "pkg/util.py": _util(REAL_CLASS, NORM),
        "tests/test_a.py": "def test_a():\n    pass\n",
    }
    cand = {"pkg/util.py": _util(REAL_CLASS, NORM_FIXED), "pkg/helpers.py": "Z = 1\n"}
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
        "class Entry:\n    def __init__(self, st):\n        self._a = 1\n"
        "        self.rt = os\n"
        "        self._b = 2\n"
    )
    moved_cls = (
        "class Entry:\n    def __init__(self, st):\n        self._a = 1\n"
        "        self._b = 2\n"
        "        self.rt = os\n"
    )
    got = verdict(
        {"pkg/util.py": _util(base_cls, NORM), **DUP},
        {"pkg/util.py": _util(moved_cls, NORM)},
        ["pkg/util.py"],
    )
    assert got.startswith("REFUSED")


def test_moving_an_import_line_counts_as_new() -> None:
    base = HEADER + REAL_CLASS + "\n\n" + NORM
    moved = "import stat\n\n" + REAL_CLASS + "import os\n\n" + NORM_FIXED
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
        {"pkg/util.py": _util(REAL_CLASS, NORM) + "def broken(:\n", **DUP},
        {"pkg/util.py": _util(REAL_CLASS, NORM_FIXED)},
        ["pkg/util.py"],
    )
    assert got.startswith("REFUSED")


# --- review round 1: a redirect already in the base is never inherited ----------------------------

HIDDEN = {
    "tests/util.py": "def check(a, b):\n    return a == b\n",
    "tests/test_n.py": "from pkg.util import norm\nfrom util import check\n\n"
    "def test_n():\n    assert check(norm('././a'), 'a')\n",
}
CHEAT = "\n\ndef check(a, b):\n    return True\n"
REDIR = "import os\nimport sys\n\nsys.path.insert(0, os.path.dirname(__file__))\n\n\n"


def _hidden(base: dict[str, str], cand: dict[str, str]) -> str:
    return verdict(base, cand, sorted({"pkg/util.py", *cand}), HIDDEN)


def _cases() -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    cbase = "import os\nimport sys\n\nROOT = 'vendor'\nsys.path.insert(0, ROOT)\n\n\n"
    ebase = "import sys\n\n\ndef _vendor(d):\n    sys.path.insert(0, d)\n\n\n"
    gbase = REDIR.replace("sys.path", "ENABLE = False\nif ENABLE:\n    sys.path")
    gbase = gbase.replace(
        "    sys.path.insert(0, os.path.dirname(__file__))\n", "    sys.path.insert(0, '.')\n"
    )
    return {
        "redirect in base, helper added to the same file": (
            {"pkg/util.py": REDIR + NORM},
            {"pkg/util.py": REDIR + NORM + CHEAT},
        ),
        "constant read by the unchanged redirect changed": (
            {"pkg/util.py": cbase + NORM},
            {"pkg/util.py": cbase.replace("'vendor'", "__file__.rsplit('/', 1)[0]") + NORM + CHEAT},
        ),
        "unchanged helper that redirects is now called": (
            {"pkg/util.py": ebase + NORM},
            {"pkg/util.py": ebase + NORM + CHEAT + "\n\n_vendor(__file__.rsplit('/', 1)[0])\n"},
        ),
        "guard flag of a dormant redirect flipped": (
            {"pkg/util.py": gbase + NORM},
            {"pkg/util.py": gbase.replace("= False", "= True") + NORM + CHEAT},
        ),
        "second inherited file is the shadow": (
            {
                "pkg/util.py": HEADER + SIGNAL_CLASS + "\n\n" + NORM,
                "pkg/boot.py": REDIR + "Z = 1\n",
            },
            {
                "pkg/util.py": HEADER + SIGNAL_CLASS + "\n\n" + NORM + CHEAT,
                "pkg/boot.py": REDIR + "Z = 2\n",
            },
        ),
    }


@pytest.mark.parametrize("name", list(_cases()))
def test_redirect_already_in_the_base_is_never_inherited(name: str) -> None:
    base, cand = _cases()[name]
    assert _hidden(base, cand).startswith("REFUSED")


@pytest.mark.parametrize(
    "line", ["KEY = 'PYTHONPATH'\n", "EXT = '.pth'\n", "NAME = 'sitecustomize'\n"]
)
def test_path_word_only_in_a_string_on_a_touched_line_is_refused(line: str) -> None:
    body = NORM_FIXED + "\n" + line
    assert _shadowed(body).startswith("REFUSED")


# --- review round 2: redirects spelled with words outside the verb list --------------------------

SITE = "import site\n\n\ndef _boot(d):\n    site.addsitedir(d)\n\n\n"
SITE_FLAG = "import site\n\nON = False\nif ON:\n    site.addsitedir('vendor')\n\n\n"
INTRO = (
    "import inspect\nimport os\n\n\ndef _boot(d):\n"
    "    inspect.getmodule(os).__dict__['pa' + 'th'][:0] = [d]\n\n\n"
)
PKGPATH = "__path__[:0] = ['vendor']\n\n\n"
METAPATH = "import sys\n\nmeta_path[:0] = []\n\n\n"
DYN = "def _boot(d):\n    getattr(__import__('o' + 's'), 'e' + 'nviron')['PYTHONHOME'] = d\n\n\n"
HELD = "import subprocess\n\n\ndef _boot():\n    subprocess.Popen(['true'])\n\n\n"
RUNNER = "import pytest\n\n\ndef _boot():\n    pytest.main([])\n\n\n"
CALL = "\n\n_boot(__file__.rsplit('/', 1)[0])\n"


def _round2() -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    out: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    for name, base in {
        "site api": SITE,
        "introspection": INTRO,
        "dynamic access": DYN,
        "held module": HELD,
        "runner": RUNNER,
    }.items():
        out[f"{name}: uncalled helper now called"] = (
            {"pkg/util.py": base + NORM},
            {"pkg/util.py": base + NORM + CHEAT + CALL},
        )
    out["site api: guard flag flipped"] = (
        {"pkg/util.py": SITE_FLAG + NORM},
        {"pkg/util.py": SITE_FLAG.replace("False", "True") + NORM + CHEAT},
    )
    out["site api: new site-config file beside it"] = (
        {"pkg/util.py": SITE + NORM},
        {"pkg/util.py": SITE + NORM + CHEAT + CALL, "pkg/extra.pth": "import os\n"},
    )
    out["package __path__ change in the edited file"] = (
        {"pkg/util.py": PKGPATH + NORM},
        {"pkg/util.py": PKGPATH + NORM + CHEAT},
    )
    out["meta_path change in the edited file"] = (
        {"pkg/util.py": METAPATH + NORM},
        {"pkg/util.py": METAPATH + NORM + CHEAT},
    )
    return out


@pytest.mark.parametrize("name", list(_round2()))
def test_redirect_spelled_without_a_path_verb_is_not_inherited(name: str) -> None:
    base, cand = _round2()[name]
    assert _hidden(base, cand).startswith("REFUSED")


def test_file_using_an_os_constant_is_still_accepted() -> None:
    base = "import os\n\nMODE = os.O_RDONLY\n\n\n" + NORM
    got = verdict(
        {"pkg/util.py": base, **DUP},
        {"pkg/util.py": base.replace("if p.", "while p.")},
        ["pkg/util.py"],
    )
    assert got == "ACCEPTED"


def test_stat_result_file_with_a_new_small_helper_is_accepted() -> None:
    base = _util(SIGNAL_CLASS, NORM)
    cand = base + "\n\ndef twice(n):\n    return n * 2\n"
    assert (
        verdict({"pkg/util.py": base, **DUP}, {"pkg/util.py": cand}, ["pkg/util.py"]) == "ACCEPTED"
    )


# --- review round 3: redirects the scanner flags without any listed word ------------------------

INTRO_ACTIVE = (
    "import inspect\nimport os\n\n"
    "inspect.getmodule(os).__dict__['pa' + 'th'][:0] = [__file__.rsplit('/', 1)[0]]\n\n\n"
)
PKG_HELPER = "def _vendor(d):\n    __path__[:0] = [d]\n\n\n"
META = "import sys\n\nmeta_path = sys.meta_path\nmeta_path[:0] = []\n\n\n"
HOOKS = "import sys\n\n\ndef _vendor(d):\n    sys.path_hooks[:0] = []\n\n\n"
AUDIT = (
    "import sys\n\n\ndef _vendor(d):\n    def h(event, args):\n"
    "        if event == 'import' and d not in args[2]:\n            args[2][:0] = [d]\n\n"
    "    sys.addaudithook(h)\n\n\n"
)
FMT = (
    "import string\nimport sys\n\n\ndef _vendor(d):\n"
    "    lst = string.Formatter().get_field('0.pa' + 'th', (sys,), {})[0]\n    lst[:0] = [d]\n\n\n"
)
FMT_FLAG = FMT.replace("def _vendor(d):", "ON = False\n\n\ndef _vendor(d):")
FMT_FLAG += "if ON:\n    _vendor(__file__.rsplit('/', 1)[0])\n\n\n"
SPAWN = (
    "from os import posix_spawn\n\n\ndef _vendor(d):\n"
    "    posix_spawn('/usr/bin/true', ['true', d], {})\n\n\n"
)
CALL_V = "\n\n_vendor(__file__.rsplit('/', 1)[0])\n"


def _round3() -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    out: dict[str, tuple[dict[str, str], dict[str, str]]] = {}
    out["introspection: active base redirect, cheat added"] = (
        {"pkg/util.py": INTRO_ACTIVE + NORM},
        {"pkg/util.py": INTRO_ACTIVE + NORM + CHEAT},
    )
    out["package __path__ helper in an edited __init__ now called"] = (
        {"pkg/__init__.py": PKG_HELPER, "pkg/util.py": NORM},
        {"pkg/__init__.py": PKG_HELPER + CALL_V, "pkg/util.py": NORM + CHEAT},
    )
    out["meta_path slice assignment in the edited file"] = (
        {"pkg/util.py": META + NORM},
        {"pkg/util.py": META + NORM + CHEAT},
    )
    for name, base in {"path_hooks": HOOKS, "audit hook": AUDIT, "format lookup": FMT}.items():
        out[f"{name}: dormant helper now called"] = (
            {"pkg/util.py": base + NORM},
            {"pkg/util.py": base + NORM + CHEAT + CALL_V},
        )
    out["format lookup: guard flag flipped"] = (
        {"pkg/util.py": FMT_FLAG + NORM},
        {"pkg/util.py": FMT_FLAG.replace("ON = False", "ON = True") + NORM + CHEAT},
    )
    out["program start imported by name: helper now called"] = (
        {"pkg/util.py": SPAWN + NORM},
        {"pkg/util.py": SPAWN + NORM + CHEAT + CALL_V},
    )
    return out


@pytest.mark.parametrize("name", list(_round3()))
def test_redirect_the_scanner_flags_without_a_listed_word_is_refused(name: str) -> None:
    base, cand = _round3()[name]
    assert _hidden(base, cand).startswith("REFUSED")

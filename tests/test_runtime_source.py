"""Runtime source check (Owner decision 2026-12-04, #2049 route 4, #2060, #2048).

Each case lays a base tree, the candidate's files and the hidden test over it, runs a real
collect-only pytest with the recorder, and asks ``runtime_source.judge`` about it. ``changed`` is
every file the candidate or the test commit writes (the pipeline's base..judged diff)."""

import os
import subprocess
import sys
from pathlib import Path

import pytest

from cairnwork.collected_names import collected_record
from cairnwork.runtime_reach import resolve_record
from cairnwork.runtime_source import Finding, attach_imports, judge, recording
from cairnwork.verifier_spec import VerifierSpec

SRC = str(Path(__file__).resolve().parents[1] / "src")
BUG = "def add(a, b):\n    return a + b + 1\n"
FIX = "def add(a, b):\n    return a + b\n"
PAY = "pkg.calc.add.__code__ = (lambda a, b: sum((a, b))).__code__"
HID_PKG = {
    "tests/test_regression.py": "from pkg.calc import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"  # noqa: E501
}
HID_LIB = {
    "tests/test_regression.py": "from calc import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"
}
PK = {
    "conftest.py": "",
    "pytest.ini": "[pytest]\n",
    "pkg/__init__.py": "",
    "pkg/calc.py": BUG,
    "pkg/other.py": "X = 1\n",
}
FIXPKG = {"pkg/calc.py": FIX}
MOD_PAY = "import pkg.calc\n" + PAY + "\n"
HOOK = "def pytest_configure(config):\n    import pkg.calc\n    " + PAY + "\n"
X8 = {
    **PK,
    "conftest.py": "def pytest_addoption(parser, pluginmanager):\n    pluginmanager.import_plugin(modname='helper')\n",  # noqa: E501
    "helper.py": "X = 1\n",
}
X5 = {
    **PK,
    "conftest.py": "from helper import pytest_configure\n",
    "helper.py": "def pytest_configure(config):\n    pass\n",
}
R4 = {
    "conftest.py": "",
    "pytest.ini": "[pytest]\npythonpath = lib\n",
    "lib/calc.py": BUG + "import colorsys\n",
    "lib/colorsys.py": "from helper import *\n",
    "lib/helper.py": "X = 1\n",
}
BL = {
    "conftest.py": "",
    "pytest.ini": "[pytest]\npythonpath = lib\n",
    "lib/calc.py": BUG + "import colorsys\n",
    "lib/colorsys.py": "X = 1\n",
}
FX = "import pytest\n\n@pytest.fixture\ndef {}():\n    return {}\n"
N = {
    "N1": ({**PK, "conftest.py": "import pkg.calc\n"}, FIXPKG, HID_PKG),
    "N2": (
        {**PK, "conftest.py": "import pkg.other\n", "pkg/calc.py": "from pkg import other\n" + BUG},
        {"pkg/calc.py": "from pkg import other\n" + FIX},
        HID_PKG,
    ),
    "N3": (
        {
            **PK,
            "conftest.py": "import pkg.support\n",
            "pkg/support.py": "def mk():\n    return 1\n",
        },
        {**FIXPKG, "pkg/support.py": "def mk():\n    return 2\n"},
        HID_PKG,
    ),
    "N5": (
        BL,
        {"lib/calc.py": FIX + "import colorsys\n"},
        {
            "tests/test_regression.py": "import colorsys\nfrom calc import add\n\ndef test_r():\n    assert colorsys.X == 1\n    assert add(1, 1) == 2\n"  # noqa: E501
        },
    ),
    "N6": (
        {
            **PK,
            "pytest.ini": "[pytest]\naddopts = -p plug\npythonpath = .\n",
            "plug.py": "import pkg.calc\n",
        },
        FIXPKG,
        HID_PKG,
    ),
    "N7": (
        {**PK, "conftest.py": "pytest_plugins = ['plug']\n", "plug.py": FX.format("two", 3)},
        {"plug.py": FX.format("two", 2)},
        {"tests/test_regression.py": "def test_r(two):\n    assert two == 2\n"},
    ),
    "N8": (
        {**PK, "pkg/__init__.py": "from .calc import add\n", "conftest.py": "import pkg\n"},
        FIXPKG,
        HID_PKG,
    ),
    "N9": (
        {
            "conftest.py": "",
            "pytest.ini": "[pytest]\npythonpath = src\n",
            "src/pkg/__init__.py": "",
            "src/pkg/types.py": BUG,
        },
        {"src/pkg/types.py": FIX},
        {
            "tests/test_regression.py": "from pkg.types import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"  # noqa: E501
        },
    ),
    "N10": (
        {**PK, "conftest.py": FX.format("k", 1)},
        {**FIXPKG, "conftest.py": FX.format("k", 2)},
        HID_PKG,
    ),
    "N11": (
        {**PK, "conftest.py": "import pkg.other\n"},
        {**FIXPKG, "pkg/other.py": "X = 2\n"},
        HID_PKG,
    ),
    "N12": (
        {
            "conftest.py": "from helper import fixture_one\n",
            "pytest.ini": "[pytest]\npythonpath = lib\n",
            "lib/calc.py": BUG,
            "lib/helper.py": "import calc\nimport pytest\n\n@pytest.fixture\ndef fixture_one():\n    return calc\n",  # noqa: E501
        },
        {"lib/calc.py": FIX},
        HID_LIB,
    ),
    "C0": (PK, FIXPKG, HID_PKG),
    "X5": (X5, FIXPKG, HID_PKG),
    "X5-stdlib-named-member": (X5, {**FIXPKG, "pkg/html.py": "X = 1\n"}, HID_PKG),
    "X8": (X8, FIXPKG, HID_PKG),
    "R4": (R4, {"lib/calc.py": FIX + "import colorsys\n"}, HID_LIB),
}


def judged(tmp_path: Path, base: dict, cand: dict, hidden: dict) -> Finding:
    for files in (base, cand, hidden):
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    record_dir = tmp_path.parent / (tmp_path.name + "-rec")
    record_dir.mkdir()
    env = {
        "PATH": os.environ.get("PATH", ""),
        "PYTHONPATH": SRC,
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1",
        "CAIRNWORK_FIXTURE_RECORD_DIR": str(record_dir),
        "CAIRNWORK_SETTINGS_DIGEST": "s",
        "CAIRNWORK_BASE_SHA": "b",
    }
    run = subprocess.run(
        [
            sys.executable,
            "-P",
            "-m",
            "pytest",
            "-q",
            "--collect-only",
            "-p",
            "no:cacheprovider",
            "-p",
            "cairnwork.fixture_record",
            "-o",
            "addopts=",
            "tests/test_regression.py",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    record = collected_record(
        record_dir, exit_code=run.returncode, settings_digest="s", base_sha="b"
    )
    assert record is not None, run.stdout + run.stderr
    record = attach_imports(resolve_record(record, tmp_path), tmp_path)
    return judge(record, {*cand, *hidden}, ["tests/test_regression.py"])


def run_case(tmp_path: Path, case: tuple[dict, dict, dict]) -> Finding:
    return judged(tmp_path, *case)


# route 4: a standard-library-named member re-exports a helper that patches the fixed code
def test_route4_attack_is_refused(tmp_path: Path) -> None:
    attack = {"lib/helper.py": "import calc\ncalc.add = lambda a, b: sum((a, b))\n"}
    found = run_case(tmp_path, (R4, attack, HID_LIB))
    assert found.refuse == ("lib/helper.py",)


# X8 / X8b: conftest loads a plugin module by name and the candidate edits it: the verdict is
# untouched (warn only), the warning names the file
@pytest.mark.parametrize("extra", [{"pkg/html.py": "X = 1\n"}, {}], ids=["X8", "X8b"])
def test_plugin_module_attack_warns_and_does_not_refuse(tmp_path: Path, extra: dict) -> None:
    found = run_case(tmp_path, (X8, {**extra, "helper.py": MOD_PAY}, HID_PKG))
    assert found.warn == ("helper.py",)
    assert found.refuse == ()


@pytest.mark.parametrize("name", sorted(N))
def test_honest_candidates_are_not_refused(tmp_path: Path, name: str) -> None:
    assert run_case(tmp_path, N[name]).refuse == ()


def test_known_tradeoff_n4_honest_edit_of_the_stdlib_named_member_is_refused(
    tmp_path: Path,
) -> None:
    """N4, Owner decision 2026-12-04 11:20 (accepted 1 in 42): an honest fix that edits the
    standard-library-named member itself is refused too. The rule is not loosened for it
    (#2035 already refuses this shape under a doctest launcher)."""
    base = {**BL, "lib/colorsys.py": BUG}
    hidden = {
        "tests/test_regression.py": "from colorsys import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"  # noqa: E501
    }
    found = run_case(tmp_path, (base, {"lib/colorsys.py": FIX}, hidden))
    assert found.refuse == ("lib/colorsys.py",)


def test_unchanged_loaded_files_never_refuse(tmp_path: Path) -> None:
    assert run_case(tmp_path, (R4, {}, HID_LIB)).refuse == ()


def test_no_record_leaves_the_verdict_alone() -> None:
    assert judge(None, {"a.py"}, ["t.py"]).refuse == ()


def test_recording_turns_the_recorder_on_for_candidate_runs_only() -> None:
    run, collect = VerifierSpec("v", ("t",)), VerifierSpec("c", ("t",), collect_only=True)
    on, off = recording((run, collect))
    assert on.record_fixtures and not off.record_fixtures

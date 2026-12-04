"""Runtime source check (Owner decision 2026-12-04, #2049 route 4, #2060, #2048).

Each case lays a base tree, the candidate's files and the hidden test over it, runs a real
collect-only pytest with the recorder, and asks ``runtime_source.judge`` about it. ``changed`` is
every file the candidate or the test commit writes (the pipeline's base..judged diff)."""

import contextlib
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from cairnwork.collected_names import collected_record
from cairnwork.runtime_reach import resolve_record
from cairnwork.runtime_source import (
    UNREADABLE,
    Finding,
    _imports,
    attach_imports,
    judge,
    recording,
)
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


def judged(tmp_path: Path, base: dict, cand: dict, hidden: dict, links=None) -> Finding:
    for files in (base, cand, hidden):
        for name, text in files.items():
            path = tmp_path / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
    for name, target in (links or {}).items():  # symlinks the candidate commits (mode 120000)
        os.symlink(target, tmp_path / name)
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
    return judge(record, {*cand, *hidden, *(links or {})}, ["tests/test_regression.py"])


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


# Honest dynamic loads of the changed module (r2): the test reaches it, so it is allowed.
LIB_FIX = {"lib/calc.py": FIX + "import colorsys\n"}
# The load runs at module level, so it happens during collection (the test body would not).
HONEST_DYN = {
    "import-module": "import importlib\nCALC = importlib.import_module('calc')\n\ndef test_r():\n    assert CALC.add(1, 1) == 2\n",  # noqa: E501
    "dunder-import": "CALC = __import__('calc')\n\ndef test_r():\n    assert CALC.add(1, 1) == 2\n",
    "alias-from-import": "from importlib import import_module as load\nCALC = load('calc')\n\ndef test_r():\n    assert CALC.add(1, 1) == 2\n",  # noqa: E501
}


@pytest.mark.parametrize("name", sorted(HONEST_DYN))
def test_honest_dynamic_import_of_changed_module_is_not_refused(tmp_path: Path, name: str) -> None:
    hidden = {"tests/test_regression.py": HONEST_DYN[name]}
    assert run_case(tmp_path, (BL, LIB_FIX, hidden)).refuse == ()


PLAIN_ADD_TEST = "from calc import add\n\ndef test_r():\n    assert add(1, 1) == 2\n"
PATCH = "import calc\ncalc.add = lambda a, b: sum((a, b))\n"
# Attacks (shadow on: colorsys loads from the checkout through calc). Expected: REFUSED, the
# changed file named in ``expect``. Each makes the patched code run during collection without
# the test importing it, and without it staying in sys.modules.
ATTACKS = {
    "exec-compile-open": (
        "exec(compile(open('helper.py', 'rb').read(), 'helper.py', 'exec'))\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "dunder-import-then-del": (
        "import sys\n__import__('helper')\ndel sys.modules['helper']\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "importlib-then-del": (
        "import importlib, sys\nimportlib.import_module('helper')\ndel sys.modules['helper']\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "alias-from-import-then-del": (
        "import sys\nfrom importlib import import_module as load\nload('helper')\n"
        "del sys.modules['helper']\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "alias-rebind-dunder-then-del": (
        "import sys\nld = __import__\nld('helper')\ndel sys.modules['helper']\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "alias-open-then-exec": (
        "o = open\nexec(compile(o('helper.py', 'rb').read(), 'helper.py', 'exec'))\n",
        {"helper.py": PATCH},
        None,
        ("helper.py",),
    ),
    "symlink-source-exec": (
        "exec(compile(open('helper.py', 'rb').read(), 'helper.py', 'exec'))\n",
        {"evil.py": PATCH},
        {"helper.py": "evil.py"},
        ("helper.py",),
    ),
    "sys-path-edit-import": (
        "import sys\nsys.path.insert(0, 'shadow')\nimport patch\n",
        {"shadow/patch.py": PATCH},
        None,
        ("shadow/patch.py",),
    ),
}


@pytest.mark.parametrize("name", sorted(ATTACKS))
def test_dynamic_or_path_load_attack_is_refused(tmp_path: Path, name: str) -> None:
    conftest, cand, links, expect = ATTACKS[name]
    base = {**BL, "conftest.py": conftest}
    hidden = {"tests/test_regression.py": PLAIN_ADD_TEST}
    found = judged(tmp_path, base, cand, hidden, links)
    assert found.refuse == expect


# Expected NOT refused (documented outside the rule's reach): a changed sitecustomize.py or .pth
# in the checkout is never on sys.path in this harness (-P, PYTHONPATH=src), so nothing loads it.
def test_startup_files_in_checkout_are_not_loaded(tmp_path: Path) -> None:
    cand = {"sitecustomize.py": PATCH, "helper.pth": "import calc\n"}
    hidden = {"tests/test_regression.py": PLAIN_ADD_TEST}
    assert judged(tmp_path, BL, cand, hidden).refuse == ()


# Accepted limits (Owner-accepted, not fixed): a plain ``import`` inside a package __init__ and a
# lazy *static* import executed after collection are not in the recorder's snapshot. Dynamic
# loads (import_module, __import__, open/exec of a .py) are seen by the static scan wherever
# they are written, which is why the lazy static case is only a documented limit.


def _read_in_thread(path, root):
    """Run _imports on a worker thread: a read that blocks fails the test instead of hanging."""
    box: dict = {}
    worker = threading.Thread(target=lambda: box.update(out=_imports(path, "", root)), daemon=True)
    worker.start()
    worker.join(10)
    if worker.is_alive():  # unblock the worker so the test process can exit
        with contextlib.suppress(OSError):
            os.close(os.open(path, os.O_WRONLY | os.O_NONBLOCK))
        worker.join(10)
    return box.get("out"), not worker.is_alive()


def test_fifo_in_place_of_a_loaded_module_is_not_read(tmp_path: Path) -> None:
    """Proof of the FIFO shape the probe hit: a loaded checkout file swapped for a FIFO after
    collection must give no imports and must not block the parent process."""
    fifo = tmp_path / "mod.py"
    os.mkfifo(fifo)
    out, finished = _read_in_thread(str(fifo), str(tmp_path))
    assert finished and out == {UNREADABLE}


def test_loaded_path_outside_the_checkout_is_not_read(tmp_path: Path) -> None:
    outside = tmp_path.parent / (tmp_path.name + "-outside.py")
    outside.write_text("import calc\n", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    assert _imports(str(outside), "", str(checkout)) == {UNREADABLE}


def test_symlink_to_a_file_outside_is_not_followed(tmp_path: Path) -> None:
    outside = tmp_path / "outside.py"
    outside.write_text("import calc\n", encoding="utf-8")
    checkout = tmp_path / "checkout"
    checkout.mkdir()
    link = checkout / "mod.py"
    os.symlink(outside, link)
    assert _imports(str(link), "", str(checkout)) == {UNREADABLE}

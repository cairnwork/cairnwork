"""Known static reachability limits tracked in #2049; these are expected to fail."""

from pathlib import Path

import pytest

from cairnwork.collected_names import CollectedRecord
from cairnwork.runtime_source import _imports, judge


def _finding(root: Path, conftest: str, calc: str, helper_loaded: bool):
    source = {
        "conftest.py": conftest,
        "tests/test_r.py": "from calc import add\n",
        "lib/calc.py": calc,
        "lib/colorsys.py": "X = 1\n",
        "lib/helper.py": "X = 1\n",
    }
    for name, content in source.items():
        file = root / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content)
    loaded = [
        ("conftest", "conftest.py"),
        ("test_r", "tests/test_r.py"),
        ("calc", "lib/calc.py"),
        ("colorsys", "lib/colorsys.py"),
    ]
    if helper_loaded:
        loaded.append(("helper", "lib/helper.py"))
    entries = tuple((name, str(root / file)) for name, file in loaded)
    imports = tuple(
        (str(root / file), tuple(_imports(str(root / file), "", str(root)))) for _, file in loaded
    )
    record = CollectedRecord(
        frozenset(),
        (),
        (),
        (),
        root=str(root),
        loaded_start=entries,
        loaded_finish=entries,
        imports=imports,
    )
    return judge(record, {"lib/helper.py"}, ["tests/test_r.py"])


@pytest.mark.xfail(strict=True, reason="residual #2049")
def test_nonconstant_import_module_then_remove_from_sys_modules(tmp_path):
    conftest = (
        "import importlib, sys\nname = 'hel' + 'per'\n"
        "importlib.import_module(name)\ndel sys.modules['helper']\n"
    )
    assert _finding(tmp_path, conftest, "import colorsys\n", False).refuse


@pytest.mark.xfail(strict=True, reason="residual #2049")
def test_runpy_run_path_of_changed_helper(tmp_path):
    conftest = "import runpy\nrunpy.run_path('lib/helper.py')\n"
    assert _finding(tmp_path, conftest, "import colorsys\n", False).refuse


@pytest.mark.xfail(strict=True, reason="residual #2049")
def test_dead_static_import_must_not_make_helper_reached(tmp_path):
    calc = "import colorsys\nif False: import helper\n"
    assert _finding(tmp_path, "", calc, True).refuse

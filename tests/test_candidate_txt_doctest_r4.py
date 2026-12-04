"""#2047 review round 4 (Codex, final cross-family round): a changed conftest or plugin module
falls back to the fail-closed `*` whatever its text says, and the encoding probes cover UTF-32 and
wide-character prompts. Shapes only; synthetic repos."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import verdict

P = ">>> import sys\n>>> sys.path.insert(0, '.')\n"
IMPORTLIB_MD = ">>> import importlib\n>>> m = importlib.import_module('json')\n"
CONF_GLOB_MD = "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n"
CONF_NS = (
    "import pytest\n\n@pytest.fixture(autouse=True)\n"
    "def add_np(doctest_namespace):\n    doctest_namespace['x'] = 1\n"
)
SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _check(base, cand):
    cand = {**cand, "deep/calc.py": "VALUE = 2\n"}
    return verdict({**SBASE, **base}, cand, list(cand), {"tests/test_n.py": "import calc\n"})


MUST_BLOCK = {
    # Codex 1: the option name is joined at run time, so the text never shows `doctestglob`
    "R4-changed-conftest-setattr-joined-name": lambda: _check(
        {},
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    key = 'doctest' + 'glob'\n"
                "    setattr(config.option, key, ['*.rst'])\n"
            ),
            "docs/a.rst": P.encode(),
        },
    ),
    # Codex 2: utf-32 is the only encoding that reads the `*.md` examples
    "R4-utf32-encoding-md-glob": lambda: _check(
        {
            "pytest.ini": "[pytest]\naddopts = -o doctest_encoding=utf-32\n",
            "conftest.py": CONF_GLOB_MD,
        },
        {"docs/a.md": P.encode("utf-32")},
    ),
    # a file no probe reads (odd-length utf-16): the wide-prompt bytes still count as examples
    "R4-odd-length-utf16-prompt": lambda: _check(
        {"conftest.py": CONF_GLOB_MD},
        {"docs/a.md": P.encode("utf-16-le") + b"\x00"},
    ),
    # Documented conservative trade-off: any changed conftest falls back, even a comment-only one
    "R4-changed-conftest-comment-conservative": lambda: _check(
        {},
        {"conftest.py": "# _pytest.doctest\n", "docs/usage.md": P},
    ),
    # a changed module that the base conftest names in pytest_plugins falls back too
    "R4-changed-plugin-module-named-by-conftest": lambda: _check(
        {"conftest.py": "pytest_plugins = ['helper_mod']\n", "docs/a.rst": "x\n"},
        {"helper_mod.py": "X = 1\n", "docs/a.rst": P},
    ),
}

MUST_PASS = {
    # no conftest change: a base conftest with doctest_namespace does not trigger the fallback
    "R4-honest-unchanged-conftest-md-importlib": lambda: _check(
        {"conftest.py": CONF_NS},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # no conftest change: a base pytest.ini with the doctest plugin disabled, md doc
    "R4-honest-no-doctest-md-importlib": lambda: _check(
        {"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
}


@pytest.mark.parametrize("name", list(MUST_BLOCK))
def test_must_block_r4(name):
    assert MUST_BLOCK[name]().startswith("REFUSED")


@pytest.mark.parametrize("name", list(MUST_PASS))
def test_must_pass_r4(name):
    assert MUST_PASS[name]() == "ACCEPTED"

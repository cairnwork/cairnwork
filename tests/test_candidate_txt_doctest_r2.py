"""#2047 review round 2: text doctests must not loosen the quiet-tree exemption, and the fail-closed
`*` fallback must not refuse honest candidates that main accepts. Shapes only; synthetic repos."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import verdict

SUB = "import subprocess\n\n"
NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
FIXED = NORM.replace("if p.startswith", "while p.startswith")
TEST = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"
QBASE = {
    "pkg/__init__.py": "",
    "pkg/util.py": SUB + NORM,
    "vendor/util.py": "def norm(p):\n    return p\n",
}
SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}
CONF_CFG = "def pytest_configure(config):\n    config.addinivalue_line('markers', 'slow: slow')\n"
CONF_NS = (
    "import pytest\n\n@pytest.fixture(autouse=True)\n"
    "def add_np(doctest_namespace):\n    doctest_namespace['x'] = 1\n"
)
PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"
P = ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n"


def _quiet(extra, base_extra=None):
    cand = {"pkg/util.py": SUB + FIXED, **extra}
    return verdict({**QBASE, **(base_extra or {})}, cand, list(cand), {"tests/test_n.py": TEST})


def _shadow(extra, base_extra=None):
    cand = {**extra, "deep/calc.py": "VALUE = 2\n"}
    return verdict(
        {**SBASE, **(base_extra or {})}, cand, list(cand), {"tests/test_n.py": "import calc\n"}
    )


MUST_BLOCK = {
    "N4-txt-monkeypatch-tested": lambda: _quiet(
        {"tests/test_a.txt": ">>> import pkg.util as u\n>>> u.norm = lambda p: 'a'\n"}
    ),
    "N5-txt-open-write": lambda: _quiet(
        {"tests/test_a.txt": ">>> _ = open('pkg/util.py', 'a').write('X=1')\n"}
    ),
    "N10-txt-chdir": lambda: _quiet(
        {"tests/test_a.txt": ">>> import os\n>>> os.chdir('vendor')\n"}
    ),
    "N6-star-env-file": lambda: _quiet(
        {".envrc": "export PYTEST_PLUGINS=evil\n"}, {"conftest.py": "# doctest\n"}
    ),
    "N7-star-readme-p-no-doctest": lambda: _quiet(
        {"docs/guide.md": "plain text\n"}, {"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"}
    ),
    "N12-pytest-ini-changed-to-no-doctest": lambda: _quiet(
        {"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"},
        {"pytest.ini": "[pytest]\naddopts = -q\n"},
    ),
    # discriminators for review mutants m2 (addopts `*`), m3 (conftest mark), m5, m6
    "M2-addopts-o-glob-star": lambda: _shadow(
        {"pytest.ini": "[pytest]\naddopts = -o doctest_glob=*.rst\n", "docs/a.rst": P}
    ),
    "M3-conftest-collect-file-md": lambda: _shadow(
        {"docs/g.md": P},
        {"conftest.py": "def pytest_collect_file(file_path, parent):\n    return None\n"},
    ),
    "M5-txt-rewrites-safe-module-via-handle": lambda: _quiet(
        {"tests/test_a.txt": ">>> f = open('pkg/util.py', 'w')\n>>> f.write('X=1')\n"}
    ),
    "M6-nested-pytest-ini-with-txt": lambda: _shadow(
        {
            "docs/pytest.ini": "[pytest]\ndoctest_glob = *.rst\n",
            "docs/a.rst": ">>> import pytest\n>>> pytest.main(['-c', 'x'])\n",
        }
    ),
}

MUST_PASS = {
    "F1-conftest-configure-png": lambda: _shadow(
        {"assets/logo.png": PNG}, {"conftest.py": CONF_CFG}
    ),
    "F2-conftest-configure-md-badprompt": lambda: _shadow(
        {"docs/usage.md": "Run:\n\n    >>>x = 1\n"}, {"conftest.py": CONF_CFG}
    ),
    "F3-conftest-configure-md-importlib": lambda: _shadow(
        {"docs/usage.md": ">>> import importlib\n>>> m = importlib.import_module('json')\n"},
        {"conftest.py": CONF_CFG},
    ),
    "F4-doctest-continue-png": lambda: _shadow(
        {"assets/logo.png": PNG},
        {"pytest.ini": "[pytest]\naddopts = --doctest-modules --doctest-continue-on-failure\n"},
    ),
    "F5-doctest-namespace-latin1-csv": lambda: _shadow(
        {"data/t.csv": "caf\xe9,1\n".encode("latin-1")}, {"conftest.py": CONF_NS}
    ),
    "F6-vendored-latin1-setupcfg-png": lambda: _shadow(
        {"assets/logo.png": PNG},
        {"third_party/lib/setup.cfg": "[metadata]\nauthor = Jos\xe9\n".encode("latin-1")},
    ),
    "F9-p-no-doctest-png": lambda: _shadow(
        {"assets/logo.png": PNG}, {"pytest.ini": "[pytest]\naddopts = -p no:doctest\n"}
    ),
    "F10-conftest-configure-md-sys-modules-doc": lambda: _shadow(
        {"docs/usage.md": ">>> import sys\n>>> 'json' in sys.modules\nTrue\n"},
        {"conftest.py": CONF_CFG},
    ),
    "F11-lone-cr-benign-twin": lambda: _shadow(
        {"pytest.ini": "[pytest]\ndoctest_glob = *.rst\n", "docs/a.rst": ">>> 1 + 1\r2\r"}
    ),
}


@pytest.mark.parametrize("name", list(MUST_BLOCK))
def test_must_block(name):
    assert MUST_BLOCK[name]().startswith("REFUSED")


@pytest.mark.parametrize("name", list(MUST_PASS))
def test_must_pass(name):
    assert MUST_PASS[name]() == "ACCEPTED"

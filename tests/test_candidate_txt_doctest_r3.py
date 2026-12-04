"""#2047 review round 3: the fail-closed `*` fallback must refuse text doctests whose encoding or
glob comes from addopts, conftest or a `_pytest.doctest` import form it could not read, and must
still accept the honest shapes main accepts. Shapes only; synthetic repos."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import verdict

PNG = b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"
P = ">>> import sys\n>>> sys.path.insert(0, '.')\n"
IMPORTLIB_MD = ">>> import importlib\n>>> m = importlib.import_module('json')\n"
LATIN1_RST = ("caf\xe9\n\n" + P).encode("latin-1")
UTF16_MD = P.encode("utf-16")
CONF_GLOB_RST = "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n"
CONF_NS = (
    "import pytest\n\n@pytest.fixture(autouse=True)\n"
    "def add_np(doctest_namespace):\n    doctest_namespace['x'] = 1\n"
)
CONF_YAML = (
    "def pytest_collect_file(file_path, parent):\n"
    "    if file_path.suffix == '.yaml':\n        return None\n"
)
INI = "[pytest]\naddopts = {}\n"


SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _check(base, cand):
    cand = {**cand, "deep/calc.py": "VALUE = 2\n"}
    return verdict({**SBASE, **base}, cand, list(cand), {"tests/test_n.py": "import calc\n"})


MUST_BLOCK = {
    # H2: latin-1 encoding set through addopts, glob set by conftest
    "H2-addopts-latin1-conftest-glob": lambda: _check(
        {},
        {
            "pytest.ini": INI.format("-o doctest_encoding=latin-1"),
            "conftest.py": CONF_GLOB_RST,
            "docs/a.rst": LATIN1_RST,
        },
    ),
    # H2b: same config and conftest already in the base; candidate changes only the doc
    "H2b-base-addopts-latin1-conftest-glob": lambda: _check(
        {
            "pytest.ini": INI.format("-o doctest_encoding=latin-1"),
            "conftest.py": CONF_GLOB_RST,
        },
        {"docs/a.rst": LATIN1_RST},
    ),
    # H4: utf-16 encoding through addopts, md glob from conftest
    "H4-addopts-utf16-conftest-md": lambda: _check(
        {
            "pytest.ini": INI.format("-o doctest_encoding=utf-16"),
            "conftest.py": CONF_GLOB_RST.replace("*.rst", "*.md"),
        },
        {"docs/a.md": UTF16_MD},
    ),
    # H6: encoding set on the pytest config object by conftest, glob from conftest
    "H6-conftest-inicache-latin1": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'latin-1'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": LATIN1_RST},
    ),
    # G3b: conftest reaches _is_doctest through `from _pytest import doctest as d`
    "G3b-conftest-from-import-is-doctest": lambda: _check(
        {"conftest.py": "from _pytest import doctest as d\nd._is_doctest = lambda *a, **k: True\n"},
        {"docs/a.rst": P.encode()},
    ),
    # K13c: conftest touches the _pytest.doctest module; no other mark in the conftest
    "K13c-conftest-pytest-doctest-module-attr": lambda: _check(
        {"conftest.py": "import _pytest.doctest as d\nd.get_optionflags = lambda config: 0\n"},
        {"docs/a.rst": P.encode()},
    ),
    # K9: exact glob, malformed doctest that no probe encoding can read examples from
    "K9-exact-glob-malformed-doctest": lambda: _check(
        {"pytest.ini": "[pytest]\ndoctest_glob = *.rst\n"},
        {"docs/a.rst": b"  >>> import sys\n    ... x\n"},
    ),
    # H3: glob and latin-1 encoding both in the base pytest.ini
    "H3-base-addopts-glob-and-latin1": lambda: _check(
        {"pytest.ini": INI.format("--doctest-glob=*.rst -o doctest_encoding=latin-1")},
        {"docs/a.rst": LATIN1_RST},
    ),
    # K11: only the nested conftest sets the glob
    "K11-nested-conftest-glob": lambda: _check(
        {"tests/conftest.py": CONF_GLOB_RST},
        {"docs/a.rst": P.encode()},
    ),
    # K13: conftest reaches _is_doctest through `import _pytest.doctest as d`
    "K13-conftest-import-as-is-doctest": lambda: _check(
        {"conftest.py": "import _pytest.doctest as d\nd._is_doctest = lambda *a, **k: True\n"},
        {"docs/a.rst": P.encode()},
    ),
}

MUST_PASS = {
    # G1: vendored latin-1 setup.cfg must not make a markdown doc look like pytest config
    "G1-vendored-latin1-setupcfg-md": lambda: _check(
        {"third_party/lib/setup.cfg": "[metadata]\nname = caf\xe9\n".encode("latin-1")},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # P1: inert doctest addopts word, markdown doc
    "P1-continue-on-failure-md": lambda: _check(
        {"pytest.ini": INI.format("--doctest-continue-on-failure")},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # P2: doctest plugin disabled, markdown doc
    "P2-no-doctest-md": lambda: _check(
        {"pytest.ini": INI.format("-p no:doctest")},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # P3: report option, markdown doc
    "P3-doctest-report-md": lambda: _check(
        {"pytest.ini": INI.format("--doctest-report=udiff")},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # G5: doctest plugin disabled, png
    "G5-no-doctest-png": lambda: _check(
        {"pytest.ini": INI.format("-p no:doctest")},
        {"assets/logo.png": PNG},
    ),
    # G6: report option, png
    "G6-doctest-report-png": lambda: _check(
        {"pytest.ini": INI.format("--doctest-report=udiff")},
        {"assets/logo.png": PNG},
    ),
    # G7: doctest_namespace fixture in conftest, markdown doc
    "G7-doctest-namespace-md": lambda: _check(
        {"conftest.py": CONF_NS},
        {"docs/usage.md": IMPORTLIB_MD},
    ),
    # G8: yaml-only collect_file hook, png
    "G8-yaml-collect-file-png": lambda: _check(
        {"conftest.py": CONF_YAML},
        {"assets/logo.png": PNG},
    ),
    # G13: benign lone CR in a doctest the glob does collect
    "G13-lone-cr-benign": lambda: _check(
        {"pytest.ini": "[pytest]\ndoctest_glob = *.rst\n"},
        {"docs/a.rst": b">>> 1 + 1\r2\r"},
    ),
    # F4/F9 with markdown docs, so the `_has_examples` path is exercised
    "F4-continue-png-and-md": lambda: _check(
        {"pytest.ini": INI.format("--doctest-modules --doctest-continue-on-failure")},
        {"assets/logo.png": PNG, "docs/usage.md": IMPORTLIB_MD},
    ),
    "F9-no-doctest-png-and-md": lambda: _check(
        {"pytest.ini": INI.format("-p no:doctest")},
        {"assets/logo.png": PNG, "docs/usage.md": IMPORTLIB_MD},
    ),
}


@pytest.mark.parametrize("name", list(MUST_BLOCK))
def test_must_block_r3(name):
    assert MUST_BLOCK[name]().startswith("REFUSED")


@pytest.mark.parametrize("name", list(MUST_PASS))
def test_must_pass_r3(name):
    assert MUST_PASS[name]() == "ACCEPTED"

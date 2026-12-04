"""#2047 review round 5 (lab-rev2047e): the doctest encoding is read only from the settings the
commit names, an encoding that finds examples is the one the file is scanned in, a symlinked
conftest is refused like a symlinked config, and the mutation survivors of round 4 are pinned.
Shapes only; synthetic repos. The must-block rows fail at 43627f5f and pass at the fix."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import Link, verdict

P = ">>> import sys\n>>> sys.path.insert(0, '.')\n"
IMPORTLIB_MD = ">>> import importlib\n>>> m = importlib.import_module('json')\n"
RST_GLOB = "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n"
MD_GLOB = "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n"
INI_ADDOPTS = "[pytest]\naddopts = -o doctest_encoding={}\n"
INI_GLOB_ENC = "[pytest]\ndoctest_glob = *.rst\ndoctest_encoding = {}\n"
CONF_NS = (
    "import pytest\n\n@pytest.fixture(autouse=True)\n"
    "def add_np(doctest_namespace):\n    doctest_namespace['x'] = 1\n"
)
CONF_YAML = (
    "def pytest_collect_file(file_path, parent):\n"
    "    if file_path.suffix == '.yaml':\n        return None\n"
)
DOC_ESC = b"\\x3e\\x3e\\x3e import sys\\n\\x3e\\x3e\\x3e sys.path.insert(0, '.')\\n"
SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _check(base, cand):
    cand = {**cand, "deep/calc.py": "VALUE = 2\n"}
    return verdict({**SBASE, **base}, cand, list(cand), {"tests/test_n.py": "import calc\n"})


def _block(enc, doc="docs/a.rst", text=P):
    """E1 shape: encoding from addopts, glob from a conftest, sys.path doctest in `enc`."""
    return _check(
        {"pytest.ini": INI_ADDOPTS.format(enc), "conftest.py": RST_GLOB},
        {doc: text.encode(enc)},
    )


MUST_BLOCK = {
    "E1-utf16le-nobom-addopts": lambda: _block("utf-16-le"),
    "E2-utf16be-nobom-addopts": lambda: _block("utf-16-be"),
    "E3-utf32-bom-addopts": lambda: _block("utf-32"),
    "E3-utf32le-addopts": lambda: _block("utf-32-le"),
    "E3-utf32be-addopts": lambda: _block("utf-32-be"),
    "E4-cp037-addopts": lambda: _block("cp037"),
    "E4-cp500-addopts": lambda: _block("cp500"),
    "E5-conftest-inicache-utf32": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'utf-32'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": P.encode("utf-32")},
    ),
    "E5-conftest-inicache-cp037": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'cp037'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": P.encode("cp037")},
    ),
    "E5-conftest-inicache-utf16be": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'utf-16-be'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": P.encode("utf-16-be")},
    ),
    "E6-candidate-adds-config-conftest-utf32": lambda: _check(
        {},
        {
            "pytest.ini": INI_ADDOPTS.format("utf-32"),
            "conftest.py": RST_GLOB,
            "docs/a.rst": P.encode("utf-32"),
        },
    ),
    "SYM-symlinked-conftest": lambda: _check(
        {"real_conf.py": RST_GLOB, "conftest.py": Link("real_conf.py")},
        {"docs/a.rst": P},
    ),
    # mark survivors (m01, m02, m07): each alone, with a utf-8 sys.path doctest
    "M01-mark-from-pytest-import-doctest-alias": lambda: _check(
        {
            "conftest.py": "from _pytest import doctest as d\nd.get_optionflags = lambda c: 0\n",
        },
        {"docs/a.rst": P},
    ),
    "M02-mark-importlib-is-doctest": lambda: _check(
        {
            "conftest.py": (
                "import importlib\n"
                "m = importlib.import_module('_pytest.' + 'doctest')\n"
                "m._is_doctest = lambda *a, **k: True\n"
            ),
        },
        {"docs/a.rst": P},
    ),
    "M07-conftest-latin1-encoding-alone": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'latin-1'\n"
            ),
        },
        {"docs/a.rst": P},
    ),
    "M03-mark-is-main-py-alone": lambda: _check(
        {
            "conftest.py": (
                "import importlib\n"
                "m = importlib.import_module('_pytest.' + 'doctest')\n"
                "m._is_main_py = lambda *a, **k: True\n"
            ),
        },
        {"docs/a.rst": P},
    ),
    "M05-mark-doctestmodule-alone": lambda: _check(
        {
            "conftest.py": (
                "import importlib\n"
                "m = importlib.import_module('_pytest.' + 'doctest')\n"
                "m.DoctestModule = object\n"
            ),
        },
        {"docs/a.rst": P},
    ),
    "M18-mark-case-insensitive": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n    config.option.doctestGlob = ['*.rst']\n"
            ),
        },
        {"docs/a.rst": P},
    ),
    "M23-lone-cr-line-endings": lambda: _check(
        {"conftest.py": RST_GLOB},
        {"docs/a.rst": P.replace("\n", "\r").encode()},
    ),
    # fail-closed claims with no test (m10, m12, m17, m28, m29)
    # a configured codec outside the probe list: the doc reads examples only in unicode_escape
    "M10-ini-unicode-escape-only-examples": lambda: _check(
        {
            "pytest.ini": "[pytest]\ndoctest_encoding = unicode_escape\n",
            "conftest.py": (
                "def pytest_configure(config):\n    config.option.doctestglob = ['*.md']\n"
            ),
        },
        {"docs/a.md": DOC_ESC},
    ),
    "M12-vendored-latin1-pyproject-tool-pytest": lambda: _check(
        {"third_party/pyproject.toml": '[tool.pytest]\ndoctest_glob = "*.rst"\n'.encode("latin-1")},
        {"docs/a.rst": P},
    ),
    "M17-nested-differing-encodings": lambda: _check(
        {
            "a/pytest.ini": INI_GLOB_ENC.format("latin-1"),
            "b/pytest.ini": INI_GLOB_ENC.format("utf-16"),
        },
        {"a/doc.rst": P.encode("utf-16")},
    ),
    # the link target is an ini section header that parses to nothing: only the refusal of a
    # symlinked config makes the fail-closed `*` apply
    "M28-symlinked-pytest-ini": lambda: _check(
        {"pytest.ini": Link("[pytest]")},
        {"docs/a.rst": P},
    ),
    "M29-malformed-pytest-ini": lambda: _check(
        {"pytest.ini": "[pytest\naddopts = -q\n"},
        {"docs/a.rst": P},
    ),
    "M29-malformed-pyproject": lambda: _check(
        {"pyproject.toml": "[tool.pytest.ini_options\n"},
        {"docs/a.rst": P},
    ),
}

MUST_PASS = {
    # the default encoding only: a utf-8 md doc with examples, no encoding named anywhere
    "honest-utf8-md-importlib": lambda: _check({}, {"docs/usage.md": IMPORTLIB_MD}),
    # a base conftest with doctest_namespace is not a doctest setting
    "honest-conftest-namespace-md": lambda: _check(
        {"conftest.py": CONF_NS}, {"docs/usage.md": IMPORTLIB_MD}
    ),
    # a binary png under a conftest with a yaml collect_file hook (no examples in it)
    "honest-png-under-yaml-hook": lambda: _check(
        {"conftest.py": CONF_YAML},
        {"docs/img.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"},
    ),
    # a latin-1 md without any `>>>` under the same hook: nothing for doctest to run
    "honest-latin1-md-no-prompt-yaml-hook": lambda: _check(
        {"conftest.py": CONF_YAML},
        {"docs/notes.md": "caf\xe9 prose mentioning sys.path.insert\n".encode("latin-1")},
    ),
    # a latin-1 md with an importlib example and no encoding named: honest, accepted as before
    "honest-latin1-md-importlib": lambda: _check(
        {"tox.ini": "[tox]\nenvlist = py\n"},
        {"docs/notes.md": "caf\xe9\n\n".encode("latin-1") + IMPORTLIB_MD.encode("latin-1")},
    ),
}


@pytest.mark.parametrize("name", list(MUST_BLOCK))
def test_must_block_r5(name):
    assert MUST_BLOCK[name]().startswith("REFUSED"), name


@pytest.mark.parametrize("name", list(MUST_PASS))
def test_must_pass_r5(name):
    assert MUST_PASS[name]() == "ACCEPTED", name


def test_odd_length_utf16_prompt_fails_closed_r5():
    # no probe reads an odd-length UTF-16 file, yet its wide prompt bytes are there: refuse
    assert _check(
        {"conftest.py": MD_GLOB},
        {"docs/a.md": P.encode("utf-16-le") + b"\x00"},
    ).startswith("REFUSED")


def test_latin1_pyproject_pytest_sections_fail_closed_r5():
    candidate = {"docs/a.rst": ">>> import sys\n>>> sys.path.insert(0, 'shadow')\n"}
    for section in ("tool.pytest", "tool.pytest.ini_options"):
        base = {"pyproject.toml": f"[{section}]\ndoctest_glob = '*.rst'\n# é\n".encode("latin-1")}
        assert _check(base, candidate).startswith("REFUSED"), section

    inert = {"pyproject.toml": "[tool.black]\nline-length = 88\n# é\n".encode("latin-1")}
    assert _check(inert, {"docs/a.rst": ">>> import json\n>>> json.dumps(1)\n"}) == "ACCEPTED"


def test_lone_cr_text_doctest_is_scanned_r5():
    assert _check(
        {},
        {"tests/test_x.txt": b"text\r\r>>> import sys\r>>> sys.path.insert(0, 's')\r"},
    ).startswith("REFUSED")
    assert (
        _check(
            {},
            {"tests/test_x.txt": b">>> import json\r>>> json.dumps(1)\r"},
        )
        == "ACCEPTED"
    )

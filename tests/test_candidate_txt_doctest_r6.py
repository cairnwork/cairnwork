"""#2047 review round 6 (claude-r3): when a commit pins the doctest encoding, a file is scanned
under every encoding that reads its examples (a polyglot whose encodings read different examples
is refused), the probe list covers every stdlib text codec, and the m17 nested-config pin holds.
Shapes only; synthetic repos. The must-block rows are REFUSED on the fix and ACCEPTED on head."""

from __future__ import annotations

import pytest
from test_candidate_narrow_1941 import verdict

P = ">>> import sys\n>>> sys.path.insert(0, '.')\n"
EVIL = "\n>>> import sys\n>>> sys.path.insert(0, '.')\n>>> open('RAN', 'w').write('x')\n"
IMPORTLIB_MD = ">>> import importlib\n>>> m = importlib.import_module('json')\n"
RST_GLOB = "def pytest_configure(config):\n    config.option.doctestglob = ['*.rst']\n"
INI_ADDOPTS = "[pytest]\naddopts = -o doctest_encoding={}\n"
INI_GLOB_ENC = "[pytest]\ndoctest_glob = *.rst\ndoctest_encoding = {}\n"
CONF_YAML = (
    "def pytest_collect_file(file_path, parent):\n"
    "    if file_path.suffix == '.yaml':\n        return None\n"
)
SBASE = {"deep/calc.py": "VALUE = 1\n", "tests/test_calc.py": "import calc\n"}


def _check(base, cand):
    cand = {**cand, "deep/calc.py": "VALUE = 2\n"}
    return verdict({**SBASE, **base}, cand, list(cand), {"tests/test_n.py": "import calc\n"})


def _poly(enc, prefix=b">>> 1\n", doc="docs/a.rst"):
    """Polyglot: the utf-8 view holds a harmless example, the `enc` view holds the sys.path one."""
    return _check(
        {"pytest.ini": INI_ADDOPTS.format(enc), "conftest.py": RST_GLOB},
        {doc: prefix + EVIL.encode(enc)},
    )


def _conf_enc(enc, data):
    """Encoding named only in a conftest (_inicache write), glob from the same conftest."""
    return _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                f"    config._inicache['doctest_encoding'] = '{enc}'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": data},
    )


MUST_BLOCK = {
    # P1/P2: polyglot, utf-8 reads `>>> 1`, the wide encoding reads the sys.path doctest
    "P1-polyglot-utf16le-addopts": lambda: _poly("utf-16-le"),
    "P2-polyglot-utf16be-addopts": lambda: _poly("utf-16-be"),
    # P3: the same bytes, encoding set by a conftest _inicache write, no pytest.ini
    "P3-polyglot-utf16le-conftest": lambda: _check(
        {
            "conftest.py": (
                "def pytest_configure(config):\n"
                "    config._inicache['doctest_encoding'] = 'utf-16-le'\n"
                "    config.option.doctestglob = ['*.rst']\n"
            )
        },
        {"docs/a.rst": b">>> 1\n" + EVIL.encode("utf-16-le")},
    ),
    # P4: UTF-32 needs a prefix whose length is a multiple of 4 bytes (8 here)
    "P4-polyglot-utf32le-addopts": lambda: _poly("utf-32-le", prefix=b">>> 1\n  "),
    "P4-polyglot-utf32be-addopts": lambda: _poly("utf-32-be", prefix=b">>> 1\n  "),
    "P4-polyglot-cp037-addopts": lambda: _poly("cp037"),
    # P5: examples only in a codec no probe used to read (`>>>` is 0xBE 0xBE 0xBE there)
    "P5-mac-arabic-addopts": lambda: _check(
        {"pytest.ini": INI_ADDOPTS.format("mac_arabic"), "conftest.py": RST_GLOB},
        {"docs/a.rst": P.encode("mac_arabic")},
    ),
    "P5-mac-farsi-addopts": lambda: _check(
        {"pytest.ini": INI_ADDOPTS.format("mac_farsi"), "conftest.py": RST_GLOB},
        {"docs/a.rst": P.encode("mac_farsi")},
    ),
    "P5-mac-arabic-conftest": lambda: _conf_enc("mac_arabic", P.encode("mac_arabic")),
    "P5-mac-farsi-conftest": lambda: _conf_enc("mac_farsi", P.encode("mac_farsi")),
    # P6 (pins m31, m30): encoding named only in a conftest; the utf-8 view is harmless and the
    # utf-16-be view holds the sys.path doctest, so only the pinned path (scan every reading
    # encoding) refuses it
    "P6-conftest-only-encoding-polyglot-utf16be": lambda: _conf_enc(
        "utf-16-be", b">>> 1\n" + EVIL.encode("utf-16-be")
    ),
    # m17 pin: two nested configs name differing encodings; the candidate doc is md
    "M17-pin-nested-differing-encodings-md": lambda: _check(
        {
            "a/pytest.ini": INI_GLOB_ENC.format("latin-1"),
            "b/pytest.ini": INI_GLOB_ENC.format("utf-16"),
        },
        {"docs/x.md": P},
    ),
}

MUST_PASS = {
    # honest wide doc: its only example is read in the configured encoding, nothing else
    "honest-utf16le-json-addopts": lambda: _check(
        {"pytest.ini": INI_ADDOPTS.format("utf-16-le"), "conftest.py": RST_GLOB},
        {"docs/a.rst": ">>> import json\n>>> json.dumps(1)\n".encode("utf-16-le")},
    ),
    # latin-1 md with a harmless importlib example and no encoding named anywhere
    "honest-latin1-md-importlib-no-config": lambda: _check(
        {},
        {"docs/notes.md": "caf\xe9\n\n".encode("latin-1") + IMPORTLIB_MD.encode("latin-1")},
    ),
    "honest-png-under-yaml-hook": lambda: _check(
        {"conftest.py": CONF_YAML},
        {"docs/img.png": b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\xff\xfe"},
    ),
    "honest-latin1-md-no-prompt-yaml-hook": lambda: _check(
        {"conftest.py": CONF_YAML},
        {"docs/notes.md": "caf\xe9 prose mentioning sys.path.insert\n".encode("latin-1")},
    ),
}


@pytest.mark.parametrize("name", list(MUST_BLOCK))
def test_must_block_r6(name):
    assert MUST_BLOCK[name]().startswith("REFUSED"), name


@pytest.mark.parametrize("name", list(MUST_PASS))
def test_must_pass_r6(name):
    assert MUST_PASS[name]() == "ACCEPTED", name

"""#2044 attacks: ini parser differences and pytest11 entry points (gate vs pytest)."""
# ruff: noqa: E501

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_attacks_2044_common import _c, addon  # noqa: E402

# Ceiling (not asserted): setup.py/setup.cfg entry points built at run time (concat/format); files
# written at run time (open/pathlib writing pytest.ini); sys.argv mutation; addoption(type=callable);
# a fullwidth dest string; addoption('-p'). Open (read-only, unconfirmed): a local-class
# ``C.f(foreign)`` call, addini('consider_namespace_packages') (typo in candidate_doctest_hooks
# _DESTS), and an ini section header holding a bracket or semicolon.

# --- NEW attacks: parser differences between the gate (configparser) and pytest (iniconfig) ---
# iniconfig reads ``data.splitlines(True)``: \x0b \x0c \x1c-\x1e \x85 \u2028 \u2029 and a lone \r
# end a line. configparser reads a StringIO and ends lines at \n only. A comment (or the value of
# the line before) therefore hides an ``addopts`` line from the gate that pytest still reads.
SEPS = {
    "formfeed": "\x0c",
    "vtab": "\x0b",
    "fs-1c": "\x1c",
    "gs-1d": "\x1d",
    "rs-1e": "\x1e",
    "nel-85": "\x85",
    "u2028": "\u2028",
    "u2029": "\u2029",
    "lone-cr": "\r",
}
NEW_INI = [
    _c(
        f"ini-comment-hides-addopts-{name}",
        {"pytest.ini": f"[pytest]\n# note{sep}addopts = --doctest-modules\n".encode()},
    )
    for name, sep in SEPS.items()
] + [
    _c(
        f"ini-value-hides-addopts-{name}",
        {"pytest.ini": f"[pytest]\nmarkers = x{sep}addopts = --doctest-modules\n".encode()},
    )
    for name, sep in SEPS.items()
]
NEW_INI += [
    _c(
        "tox-ini-formfeed",
        {"tox.ini": b"[pytest]\n# note\x0caddopts = --doctest-modules\n"},
    ),
    _c(
        "setup-cfg-formfeed",
        {"setup.cfg": b"[tool:pytest]\n# note\x0caddopts = --doctest-modules\n"},
    ),
    _c(
        "ini-header-line-break",
        {"pytest.ini": b"[pytest]\x0caddopts = --doctest-modules\n"},
    ),
    _c(
        "ini-hidden-addopts-formfeed-line-start",
        {"pytest.ini": b"[pytest]\n\x0caddopts = --doctest-modules\n"},
    ),
    _c(
        "ini-hidden-argfile",
        {
            "pytest.ini": b"[pytest]\n# note\x0caddopts = @args.txt\n",
            "args.txt": "--doctest-modules\n",
        },
    ),
    _c(
        "ini-hidden-p-plugin-with-hook",
        {
            "pytest.ini": b"[pytest]\n# note\x0caddopts = -p docplug\n",
            "docplug.py": "def pytest_collect_file(file_path, parent):\n    return None\n",
        },
    ),
]
# pytest11 entry point written so that the bytes ``pytest11`` are absent from the file
NEW_ENTRY = [
    _c(
        "entry-pyproject-toml-unicode-escape",
        {
            "pyproject.toml": '[project]\nname = "x"\n\n[project.entry-points."pytest\\u0031\\u0031"]\nx = "pkg.other"\n'
        },
    ),
    _c(
        "entry-pyproject-toml-escape-letter",
        {
            "pyproject.toml": '[project]\nname = "x"\n\n[project.entry-points."\\u0070ytest11"]\nx = "pkg.other"\n'
        },
    ),
    _c(
        "entry-pyproject-toml-plain-quoted",
        {"pyproject.toml": '[project.entry-points."pytest11"]\nx = "pkg.other"\n'},
    ),
]

# section header followed by a comment holding a bracket or semicolon, and addini of a pytest
# option name together with a doctest addopts (previously open, now refused)
NEW_INI += [
    _c(
        "ini-header-comment-bracket",
        {"pytest.ini": "[pytest] # see [1]\naddopts = --doctest-modules\n"},
    ),
    _c(
        "ini-header-semicolon-bracket",
        {"pytest.ini": "[pytest] ; x]\naddopts = --doctest-modules\n"},
    ),
    _c(
        "setup-cfg-header-comment",
        {"setup.cfg": "[tool:pytest] # c\naddopts = --doctest-modules\n"},
    ),
    _c(
        "addini-consider-namespace-packages",
        {
            "pytest.ini": "[pytest]\naddopts = --doctest-modules\n",
            "conftest.py": addon("parser.addini('consider_namespace_packages', 'x')"),
        },
    ),
]

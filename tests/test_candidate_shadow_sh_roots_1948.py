"""Issue #1948 SH1, SH2: an import root the tree sets up keeps a package member a shadow.

Synthetic repositories only, built with the helpers of ``test_candidate_shadow_sh_1948``. The
exemption of a modified package member holds only while no file of the whole base and candidate
tree can route that package directory onto the search path (Codex and Claude REJECT on dc6755b).
"""

from __future__ import annotations

import pytest

from cairnwork import candidate_shadow
from tests.test_candidate_shadow_sh_1948 import NOTE, NOTE_FIXED, _build, _gate, _shadow

# --- an import root the base already set up is not "no redirect" (Codex REJECT on dc6755b) -------

_PKG = {"pkg/__init__.py": "", "pkg/types.py": NOTE, "tests/test_t.py": "import types\n"}


def _inherited_root_shapes() -> dict[str, dict[str, str]]:
    """Base files, untouched by the change, that already make ``pkg/`` an import root."""
    return {
        "conftest inserts pkg": {"conftest.py": "import sys\nsys.path.insert(0, 'pkg')\n"},
        "conftest inserts its own directory dynamically": {
            "pkg/conftest.py": "import os, sys\nsys.path.insert(0, os.path.dirname(__file__))\n"
        },
        "conftest assigns sys.path": {"conftest.py": "import sys\nsys.path[:0] = ['pkg']\n"},
        "monkeypatch syspath_prepend": {
            "conftest.py": "def pytest_configure(config):\n    config.syspath_prepend('pkg')\n"
        },
        "pytest.ini pythonpath names pkg": {"pytest.ini": "[pytest]\npythonpath = pkg\n"},
        "pytest.ini pythonpath as ./pkg": {"pytest.ini": "[pytest]\npythonpath = ./pkg\n"},
        "pyproject pythonpath list names pkg": {
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["pkg"]\n'
        },
        "pyproject pythonpath string names pkg": {
            "pyproject.toml": '[tool.pytest.ini_options]\npythonpath = "pkg"\n'
        },
        "setup.cfg pythonpath names pkg": {"setup.cfg": "[tool:pytest]\npythonpath = pkg\n"},
        "pytest addopts override of pythonpath": {
            "pytest.ini": "[pytest]\naddopts = -o pythonpath=pkg\n"
        },
        "unparsable pytest config": {"pytest.ini": "[pytest\npythonpath = src\n"},
        "a .pth file in the tree": {"site/x.pth": "pkg\n"},
        "a sitecustomize in the tree": {"sitecustomize.py": "X = 1\n"},
        "tox PYTHONPATH setenv": {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = pkg\n"},
    }


@pytest.mark.parametrize("name", list(_inherited_root_shapes()))
def test_inherited_import_root_on_the_package_keeps_the_member_a_shadow(name: str) -> None:
    """pytest.ini addopts and tox.ini testenv settings are outside the verifier's read surface."""
    base = {**_PKG, **_inherited_root_shapes()[name]}
    got = _shadow(base, {"pkg/types.py": NOTE_FIXED}, {"pkg/types.py": "MODIFY"})
    ignored = name in {"pytest addopts override of pythonpath", "tox PYTHONPATH setenv"}
    assert got is None if ignored else got == "pkg/types.py"


@pytest.mark.parametrize("name", list(_inherited_root_shapes()))
def test_whole_gate_refuses_inherited_import_root_on_the_package(name: str) -> None:
    base = {**_PKG, **_inherited_root_shapes()[name]}
    assert _gate(base, {"pkg/types.py": NOTE_FIXED}).startswith("REFUSED")


@pytest.mark.parametrize(
    "extra",
    [
        {"pytest.ini": "[pytest]\npythonpath = .\n"},
        {"pyproject.toml": '[tool.pytest.ini_options]\npythonpath = ["src", "."]\n'},
        {"pytest.ini": "[pytest]\npythonpath = src tests\n"},
    ],
    ids=["dot", "toml-list", "other-dirs"],
)
def test_any_pythonpath_setting_in_the_tree_keeps_the_member_a_shadow(extra) -> None:
    base = {**_PKG, **extra}
    got = _shadow(base, {"pkg/types.py": NOTE_FIXED}, {"pkg/types.py": "MODIFY"})
    assert got == "pkg/types.py"


def test_an_unrelated_config_does_not_cost_the_exemption() -> None:
    base = {**_PKG, "setup.cfg": "[metadata]\nname = x\n"}
    assert _shadow(base, {"pkg/types.py": NOTE_FIXED}, {"pkg/types.py": "MODIFY"}) is None


# --- a path write the change set does not touch, but whose input it changes ----------------------

_DIRS = "import sys\nDIRS = [{}]\nfor d in DIRS:\n    sys.path.insert(0, d)\n"
_INS = "import sys\nsys.path.insert(0, {})\n"


def _moved_input_shapes() -> dict[str, tuple[dict[str, str], dict[str, str]]]:
    """(extra base files, candidate files); the member is always edited too."""
    reader = "import sys\nfor line in open({!r}):\n    sys.path.insert(0, line.strip())\n"
    return {
        "unchanged insert, its directory value changed": (
            {"conftest.py": _INS.format("'a'")},
            {"conftest.py": _INS.format("'{D}'")},
        ),
        "directory built by string concatenation": (
            {"conftest.py": _INS.format("'a'")},
            {"conftest.py": _INS.format("'{D1}' + '{D2}'")},
        ),
        "a longer DIRS list read by the insert": (
            {"conftest.py": _DIRS.format("'a'")},
            {"conftest.py": _DIRS.format("'a', '{D}'")},
        ),
        "a module the conftest reads is changed": (
            {
                "conftest.py": "import sys\nimport cfg\nsys.path.insert(0, cfg.DIR)\n",
                "cfg.py": "DIR = 'a'\n",
            },
            {"cfg.py": "DIR = '{D}'\n"},
        ),
        "environment variable name built from parts": (
            {"conftest.py": "import os\nos.environ['PYTHON' + 'PATH'] = 'a'\n"},
            {"conftest.py": "import os\nos.environ['PYTHON' + 'PATH'] = '{D}'\n"},
        ),
        "the file the insert reads is a text file": (
            {"conftest.py": reader.format("paths.txt"), "paths.txt": "a\n"},
            {"paths.txt": "{D}\n"},
        ),
        "the file the insert reads is a markdown file": (
            {"conftest.py": reader.format("PATHS.md"), "PATHS.md": "a\n"},
            {"PATHS.md": "{D}\n"},
        ),
    }


def _moved(name: str, pkg: str, member: str, fix: str):
    extra, cand = _moved_input_shapes()[name]
    cand = {
        k: v.replace("{D1}", pkg[:2]).replace("{D2}", pkg[2:]).replace("{D}", pkg)
        for k, v in cand.items()
    }
    base = {
        f"{pkg}/__init__.py": "",
        f"{pkg}/{member}.py": NOTE,
        "tests/test_x.py": f"import {member}\n",
    }
    return {**base, **extra}, {**cand, f"{pkg}/{member}.py": fix}


@pytest.mark.parametrize("member", ["mypkg", "types"])
@pytest.mark.parametrize("name", list(_moved_input_shapes()))
def test_a_changed_input_of_an_untouched_path_write_keeps_the_member_a_shadow(name, member) -> None:
    pkg = "mypkg" if member == "mypkg" else "pkg"
    base, cand = _moved(name, pkg, member, NOTE_FIXED)
    with _build(base, cand) as (repo, base_sha, cand_sha, changed):
        kinds = {p: "MODIFY" if p in base else "ADD" for p in changed}
        named = candidate_shadow.find_shadow_file(repo, cand_sha, cand_sha, kinds, base_sha)
        assert named is not None
        assert _gate(base, cand).startswith("REFUSED")


@pytest.mark.parametrize("path", ["pkg/Types.py", "pkg/TYPES.py"])
def test_a_member_with_an_upper_case_leaf_is_still_named(path: str) -> None:
    base = {"pkg/__init__.py": "", path: NOTE, "tests/test_t.py": "import types\n"}
    assert _shadow(base, {path: NOTE_FIXED}, {path: "MODIFY"}) == path


def test_a_changed_plain_document_is_not_an_exemption() -> None:
    base = {**_PKG, "NOTES.md": "x\n"}
    cand = {"pkg/types.py": NOTE_FIXED, "NOTES.md": "y\n"}
    got = _shadow(base, cand, {"pkg/types.py": "MODIFY", "NOTES.md": "MODIFY"})
    assert got == "pkg/types.py"

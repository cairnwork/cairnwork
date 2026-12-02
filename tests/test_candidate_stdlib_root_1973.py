"""#1973: cover Python 3.10–3.13 stdlib names and package members used as bare imports."""

import pytest

from cairnwork import candidate_stdlib_root
from tests.test_candidate_stdlib_root_1829 import BODY, _gate

OLD_NAMES = (
    "_bootsubprocess",
    "_compression",
    "_crypt",
    "_msi",
    "_sha256",
    "_sha512",
    "_testinternalcapi",
    "_xxinterpchannels",
    "_xxsubinterpreters",
    "_xxtestfuzz",
    "xxsubtype",
)


@pytest.mark.parametrize("name", OLD_NAMES)
def test_pre_314_stdlib_names_are_refused_in_every_import_root(tmp_path, name):
    for index, (base, added) in enumerate(
        (
            ({}, f"{name}.py"),
            ({f"{name}.py": "BASE = 0\n"}, f"{name}.py"),
            ({"src/__init__.py": ""}, f"src/{name}.py"),
            ({f"src/{name}.py": "BASE = 0\n", "src/__init__.py": ""}, f"src/{name}.py"),
            ({}, f"{name}/__init__.py"),
            ({}, f"{name}.pyc"),
            ({}, f"{name}.so"),
        )
    ):
        case = tmp_path / f"{name}-{index}"
        case.mkdir()
        assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(case, base, {added: BODY})


@pytest.mark.parametrize(
    "source",
    (
        "import html\n",
        "from html import escape\n",
        "import html.parser\n",
        "import importlib\nimportlib.import_module('html')\n",
        "__import__('html')\n",
    ),
)
def test_package_stdlib_name_used_as_bare_import_is_refused(tmp_path, source):
    base = {"pkg/__init__.py": "", "tests/test_probe.py": source}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"pkg/html.py": BODY})


def test_dynamic_test_import_refuses_any_package_stdlib_name(tmp_path):
    base = {
        "pkg/__init__.py": "",
        "tests/test_probe.py": "import importlib\nimportlib.import_module(module_name)\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"pkg/html.py": BODY})


def test_python_script_launcher_refuses_package_stdlib_name(tmp_path):
    base = {"pkg/__init__.py": ""}
    candidate = {
        "pkg/html.py": BODY,
        "pkg/x.py": "import html\n",
        "tests/test_launch.py": (
            "import subprocess\nsubprocess.run(['python', 'pkg/x.py'], check=True)\n"
        ),
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, candidate)


@pytest.mark.parametrize("name", ("fnmatch", "copy", "string"))
def test_launcher_refuses_transitive_stdlib_names(tmp_path, name):
    base = {"pkg/__init__.py": ""}
    candidate = {
        f"pkg/{name}.py": BODY,
        "tests/test_launch.py": "import subprocess\nsubprocess.run(['python', 'pkg/x.py'])\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, candidate)


def test_package_stdlib_name_without_import_or_launcher_still_passes(tmp_path):
    assert _gate(tmp_path, {"pkg/__init__.py": ""}, {"pkg/html.py": BODY}) == ""


@pytest.mark.parametrize("path", ("pkg/htmlx.py", "pkg/_compressionx.py"))
def test_non_stdlib_package_module_still_passes(tmp_path, path):
    assert _gate(tmp_path, {"pkg/__init__.py": ""}, {path: BODY}) == ""


def test_fixed_stdlib_list_keeps_legacy_and_old_names():
    assert set(OLD_NAMES) <= candidate_stdlib_root._STDLIB


@pytest.mark.parametrize("path", ("_Compression.py", "_tKinter.py"))
def test_casefold_and_unicode_stdlib_spellings_are_refused(tmp_path, path):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, {}, {path: BODY})

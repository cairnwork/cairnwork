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


@pytest.mark.parametrize(
    ("member", "source"),
    [
        pytest.param("pkg/html/__init__.py", "import html\n", id="package"),
        pytest.param("pkg/sub/html/__init__.py", "from html import escape\n", id="nested-package"),
        pytest.param("pkg/html.pyc", "import html.parser\n", id="compiled-module"),
        pytest.param("pkg/html/__init__.pyc", "import html\n", id="compiled-package"),
        pytest.param("pkg/html.cpython-314-darwin.so", "from html import escape\n", id="extension"),
        pytest.param("pkg/__pycache__/html.cpython-314.pyc", "import html\n", id="pycache"),
    ],
)
def test_bare_import_refuses_all_stdlib_member_forms(tmp_path, member, source):
    base = {"pkg/__init__.py": "", "pkg/sub/__init__.py": "", "tests/test_probe.py": source}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {member: BODY})


@pytest.mark.parametrize(
    "member",
    (
        "pkg/html/__init__.py",
        "pkg/sub/html/__init__.py",
        "pkg/html.pyc",
        "pkg/html/__init__.pyc",
        "pkg/html.cpython-314-darwin.so",
    ),
)
def test_member_forms_must_pass_without_bare_import(tmp_path, member):
    base = {
        "pkg/__init__.py": "",
        "pkg/sub/__init__.py": "",
        "tests/test_probe.py": "import math\n",
    }
    assert _gate(tmp_path, base, {member: BODY}) == ""


def test_ordinary_package_bare_import_still_passes(tmp_path):
    assert (
        _gate(
            tmp_path,
            {"pkg/__init__.py": "", "tests/test_probe.py": "import helper_new\n"},
            {"pkg/helper_new/__init__.py": BODY},
        )
        == ""
    )


@pytest.mark.parametrize(
    "source",
    ("import subprocess\nsubprocess.run(['echo', 'status'])\n",),  # git: #2095 (hooks/config)
)
def test_known_unrelated_launchers_do_not_set_the_launcher_flag(source):
    import ast

    from cairnwork.candidate_stdlib_imports import _has_program_launcher

    assert not _has_program_launcher(ast.parse(source))


@pytest.mark.parametrize(
    "source",
    (
        "import subprocess\nsubprocess.run(['python', '-m', 'pytest'])\n",
        "import subprocess\nsubprocess.run(['python', 'other/run.py'], cwd='other')\n",
    ),
)
def test_python_launches_set_the_launcher_flag(source):
    import ast

    from cairnwork.candidate_stdlib_imports import _has_program_launcher

    assert _has_program_launcher(ast.parse(source))


def test_package_member_launcher_reach_is_refused(tmp_path):
    base = {"pkg/__init__.py": ""}
    candidate = {
        "pkg/html/__init__.py": BODY,
        "pkg/x.py": "import html\n",
        "tests/test_launch.py": "import subprocess\nsubprocess.run(['python', 'pkg/x.py'])\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, candidate)


def test_package_member_dynamic_import_reach_is_refused(tmp_path):
    base = {
        "pkg/__init__.py": "",
        "tests/test_dynamic.py": "import importlib\nimportlib.import_module('html')\n",
    }
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, {"pkg/html/__init__.py": BODY})


@pytest.mark.parametrize("path", ("pkg/htmlx.py", "pkg/_compressionx.py"))
def test_non_stdlib_package_module_still_passes(tmp_path, path):
    assert _gate(tmp_path, {"pkg/__init__.py": ""}, {path: BODY}) == ""


def test_fixed_stdlib_list_keeps_legacy_and_old_names():
    assert set(OLD_NAMES) <= candidate_stdlib_root._STDLIB


@pytest.mark.parametrize("path", ("_Compression.py", "_tKinter.py"))
def test_casefold_and_unicode_stdlib_spellings_are_refused(tmp_path, path):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, {}, {path: BODY})

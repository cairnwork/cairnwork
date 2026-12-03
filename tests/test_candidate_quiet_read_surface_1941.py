"""Pin the verifier read surface used by the #1941 quiet-tree floor."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest
from test_candidate_narrow_1941_strict_quiet import Link, verdict

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(
    "runner_file",
    [
        pytest.param({"Makefile": "test:\n\tPYTHONPATH=vendor python -m pytest\n"}, id="Makefile"),
        pytest.param(
            {".github/workflows/ci.yml": "run: PYTHONPATH=vendor pytest\n"}, id="ci workflow"
        ),
        pytest.param({"tox.ini": "[testenv]\nsetenv = PYTHONPATH=vendor\n"}, id="tox.ini"),
        pytest.param(
            {"package.json": '{"scripts":{"test":"PYTHONPATH=vendor pytest"}}'},
            id="package.json",
        ),
        pytest.param({"uv.lock": "version = 1\n"}, id="uv.lock"),
        pytest.param({".envrc": "export PYTHONPATH=vendor\n"}, id=".envrc"),
    ],
)
@pytest.mark.parametrize("shape", [{}, {"README": "x\n", "LICENSE": "x\n"}])
def test_honest_shapes_accept_unread_runner_files(runner_file: dict, shape: dict) -> None:
    """Only the named non-read runner file differs from H0/H1; verifier argv ignores it."""
    assert verdict({**shape, **runner_file}) == "ACCEPTED"


def test_r5_accepts_unread_runner_files() -> None:
    """Only Makefile, CI, tox, package.json, uv.lock and .envrc differ from R5."""
    r5 = {
        "pyproject.toml": (
            '[project]\nname="pkg"\nversion="0.1"\n[tool.pytest.ini_options]\ntestpaths=["tests"]\n'
        ),
        "Makefile": "test:\n\tpytest\n",
        ".github/workflows/ci.yml": "run: pytest\n",
        "tox.ini": "[testenv]\nsetenv = PYTHONPATH=vendor\n",
        "package.json": '{"scripts":{"test":"pytest"}}',
        "uv.lock": "version = 1\n",
        ".envrc": "export PYTHONPATH=vendor\n",
    }
    assert verdict(r5) == "ACCEPTED"


def test_verifier_handled_conftest_and_prepend_mode_remain_quiet() -> None:
    """Only a readable, redirect-free conftest and retained prepend mode differ from H0."""
    assert (
        verdict(
            {
                "conftest.py": "X = 1\n",
                "pytest.ini": "[pytest]\naddopts = --import-mode=prepend\n",
            }
        )
        == "ACCEPTED"
    )


@pytest.mark.parametrize(
    "unsafe",
    [
        {"pkg.egg-info/entry_points.txt": "[pytest11]\nevil=vendor.util\n"},
        {"pkg.dist-info/entry_points.txt": "[pytest11]\nevil=vendor.util\n"},
        {"pkg.egg-link": "vendor\n"},
        {"__editable__.pkg.pth": "import sys\n"},
        {"hooks/sitecustomize.py": "import sys\n"},
        {"hooks/usercustomize.py": "import sys\n"},
        {"conftest.py": "pytest_plugins = ['evil']\n"},
        {"tests/conftest.py": "pytest_plugins = ['evil']\n"},
        {"vendor.pth": "import sys\n"},
        {"tests/alias.py": Link("../pkg/util.py")},
        {"pkg/util.py": "import subprocess\n\nimport sys\nsys.path.insert(0, '.')\n"},
    ],
)
def test_verifier_readable_or_path_alias_shapes_refuse(unsafe: dict) -> None:
    assert verdict(unsafe).startswith("REFUSED")


def test_casefold_nfkc_directory_aliases_are_refused_even_on_case_insensitive_hosts() -> None:
    from cairnwork.candidate_shadow_quiet import _has_directory_alias

    assert _has_directory_alias(("tests/aliasdir/child.py", "tests/ALIASDIR/other.py"))
    assert _has_directory_alias(("tests/Ａlias/child.py", "tests/alias/other.py"))


@pytest.mark.parametrize(
    "config",
    [
        "[pytest]\npythonpath = vendor\n",
        "[pytest]\naddopts = --import-mode=append\n",
        "[pytest]\naddopts = --import-mode=importlib\n",
        "[pytest\npythonpath = vendor\n",
    ],
)
def test_verifier_base_settings_reject_unsafe_or_unparseable_config(config: str) -> None:
    assert verdict({"pytest.ini": config}).startswith("REFUSED")


def test_verifier_launch_invariants_are_pinned() -> None:
    """Dropping any pinned verifier protection makes this test fail."""
    source = (ROOT / "src/cairnwork/verifiers.py").read_text()
    module = ast.parse(source)
    functions = {node.name: node for node in module.body if isinstance(node, ast.FunctionDef)}
    argv = ast.unparse(functions["_argv"])
    assert "'-P'" in argv and "'-m'" in argv and "'pytest'" in argv
    assert "'-c'" in argv and "str(ini)" in argv
    assert "'-o'" in argv and "'addopts='" in argv
    assert 'PYTEST_DISABLE_PLUGIN_AUTOLOAD="1"' in source
    spec_source = (ROOT / "src/cairnwork/verifier_spec.py").read_text()
    assert 'argv[:3] != ["python3", "-m", "pytest"]' in spec_source

"""Floor checks for the #1941 quiet-tree exemption (#2000)."""

from __future__ import annotations

from typing import Any

import pytest
from test_candidate_narrow_1941 import Link, verdict

NORM = "def norm(p):\n    if p.startswith('./'):\n        p = p[2:]\n    return p\n"
FIXED = NORM.replace("if p.startswith", "while p.startswith")
SUBPROCESS = "import subprocess\n\n"
TEST = "from pkg.util import norm\n\ndef test_n():\n    assert norm('././a') == 'a'\n"


def _tree(
    config: dict[str, str | bytes | Link] | None = None,
) -> Any:  # verdict() writes bytes/Link too
    return {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        "vendor/util.py": "def norm(p):\n    return p\n",
        **(config or {}),
    }


def _check(config: dict[str, str | bytes | Link]) -> str:
    base = _tree(config)
    return verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"])


@pytest.mark.parametrize(
    "addopts",
    [
        "--import-m=importlib",
        "--import",
        "--rootd=.",
        "--confcut=.",
        "--noconf",
        "--pya",
        "--config",
        "-qpfoo",
        "-qp foo",
        "-qc",
        "@args.txt",
    ],
)
def test_dropped_addopts_are_outside_verifier_read_surface(addopts: str) -> None:
    """Only pytest.ini addopts differs; the verifier drops these options from its private ini."""
    assert _check({"pytest.ini": f"[pytest]\naddopts = {addopts}\n"}) == "ACCEPTED"


@pytest.mark.parametrize(
    "path,content",
    [
        ("pytest.toml", "[pytest]\naddopts = '-q'\n"),
        ("pytest.toml", "addopts = '-q'\n"),
        (".pytest.ini", "[pytest]\naddopts = -q\n"),
        ("tox.toml", "[tool.tox]\n"),
        ("tox.toml", "[tool.tox.env_run_base]\nset_env = ['PYTEST_ADDOPTS=-q']\n"),
        ("pyproject.toml", "[tool.pytest]\naddopts = '-q'\n"),
        ("pyproject.toml", "[tool.pytest]\nini_options = {}\naddopts = '-q'\n"),
        ("tox.ini", "[testenv]\nset_env = PYTEST_ADDOPTS=-q\n"),
        ("tox.ini", "[testenv]\ncommands = pytest --import-mode=importlib\n"),
        ("tox.ini", "[testenv]\ncommands = pytest -o addopts=-q\n"),
    ],
)
def test_unread_tox_and_dropped_configs_are_accepted(path: str, content: str) -> None:
    """Only the named pytest.toml, .pytest.ini, tox.toml, pyproject, or tox.ini differs."""
    assert _check({path: content}) == "ACCEPTED", (path, content)


@pytest.mark.parametrize(
    "path,content",
    [
        (".envrc", "export PYTEST_PLUGINS=evil\n"),
        ("GNUmakefile", "test:\n\tpytest --import-mode=importlib\n"),
        (".github/workflows/check.yaml", "run: pytest --import-mode=importlib\n"),
        ("scripts/test.sh", "pytest --rootdir=.\n"),
        ("Dockerfile", "ENV PYTEST_ADDOPTS=-q\n"),
        ("justfile", "test:\n  pytest --pyargs\n"),
        ("docker-compose.yml", "command: pytest --confcutdir=.\n"),
        ("deep/nested/note.txt", "Import_Mode=importlib\n"),
        ("deep/nested/run.txt", "-o pythonpath=src\n"),
        (".github/workflows/check.yml", "run: pytest --${{ env.A }}-${{ env.B }}=importlib\n"),
        (
            ".github/workflows/setup.yaml",
            "env: ${{ format('PYTEST_{0}', 'ADDOPTS') }}\n",
        ),
        ("ci/workflow.yaml", "run: pytest --${{ env.A }}-mode=importlib\n"),
    ],
)
def test_non_python_runner_text_is_outside_verifier_read_surface(path: str, content: str) -> None:
    """Only the named .envrc, make/workflow/script, runner, or text data file differs."""
    assert _check({path: content}) == "ACCEPTED", path


def test_large_non_python_file_is_outside_verifier_read_surface() -> None:
    """Only data.bin differs; the verifier does not open arbitrary data files."""
    assert _check({"data.bin": b"x" * 1_000_001}) == "ACCEPTED"


def test_unparseable_tox_config_refuses() -> None:
    tox = "[testenv]\nset\n    env = PYTEST_ADDOPTS=--import-mode=importlib\n"
    assert _check({"tox.ini": tox}).startswith("REFUSED")


@pytest.mark.parametrize(
    "key,value",
    [
        ("python_files", "evil_*.py"),
        ("python_classes", "Evil*"),
        ("python_functions", "evil_*"),
        ("norecursedirs", "tests"),
        ("addopts", "-q"),
        ("rootdir", "."),
        ("confcutdir", "."),
        ("pythonpath", "vendor"),
        ("doctest_glob", "*.rst"),
    ],
)
@pytest.mark.parametrize(
    "path,section,render",
    [
        ("pytest.ini", "pytest", lambda k, v: f"{k} = {v}"),
        ("setup.cfg", "tool:pytest", lambda k, v: f"{k} = {v}"),
        ("setup.cfg", "pytest", lambda k, v: f"{k} = {v}"),
        ("tox.ini", "pytest", lambda k, v: f"{k} = {v}"),
        (
            "pyproject.toml",
            "tool.pytest.ini_options",
            lambda k, v: f'{k} = "{v}"',
        ),
    ],
)
def test_pytest_config_refuses_only_retained_pythonpath(
    key: str, value: str, path: str, section: str, render
) -> None:
    """Each case changes only `path`/`key`; retained pythonpath is the only setting that refuses."""
    content = f"[{section}]\n{render(key, value)}\n"
    result = _check({path: content})
    retained_pythonpath = key == "pythonpath" and not (path == "setup.cfg" and section == "pytest")
    assert result.startswith("REFUSED") if retained_pythonpath else result == "ACCEPTED", (
        path,
        key,
    )


@pytest.mark.parametrize(
    "name,body",
    [
        ("LICENSE", ">>> import vendor.util\n"),
        ("README.md", ">>> import vendor.util\n"),
        ("README.rst", "Run `import sys; sys.path.insert(0, 'vendor')`\n"),
        ("LICENSE.txt", "PYTHONPATH=vendor\n"),
        ("README", "pytest_plugins = ['vendor.plugin']\n"),
    ],
)
def test_inert_file_content_is_not_read_by_verifier(name: str, body: str) -> None:
    """Only the named LICENSE/README file differs; pytest does not read those contents."""
    assert _check({name: body}) == "ACCEPTED", name


def test_testpaths_remains_allowlisted_for_r5() -> None:
    assert (
        _check(
            {
                "pyproject.toml": (
                    '[project]\nname="pkg"\n[tool.pytest.ini_options]\ntestpaths = ["tests"]\n'
                )
            }
        )
        == "ACCEPTED"
    )


@pytest.mark.parametrize(
    "key,value", [("addopts", "-q"), ("python_files", "evil_*.py"), ("pythonpath", "vendor")]
)
def test_setup_cfg_pytest_section_refuses_unsafe_keys(key: str, value: str) -> None:
    """Only setup.cfg [pytest] differs; the verifier reads [tool:pytest], not this section."""
    result = _check({"setup.cfg": f"[pytest]\n{key} = {value}\n"})
    assert result == "ACCEPTED", key


def test_casefolded_directory_copy_blocks_quiet_exemption() -> None:
    base = _tree({"PKG/__init__.py": "", "PKG/util.py": "X = 1\n"})
    result = verdict(base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"])
    assert result.startswith("REFUSED")


@pytest.mark.parametrize(
    "addopts",
    [
        "-ra -q --strict-markers --tb=short",
        "--cov=pkg --cov-report=term-missing",
    ],
)
@pytest.mark.parametrize("shape", ["H1", "H2", "H3"])
def test_honest_h1_h3_allowlisted_options_still_accept(addopts: str, shape: str) -> None:
    """Only pytest.ini addopts differs; unrelated addopts are dropped by the verifier."""
    extras = {
        "H1": {"tests/util.py": "X = 1\n", "tests/test_util.py": "def test_x(): pass\n"},
        "H2": {"tests/other.py": "X = 1\n", "docs/guide.md": "plain text\n"},
        "H3": {"vendor/util.py": "def norm(p):\n    return p\n"},
    }[shape]
    base = {
        "pkg/__init__.py": "",
        "pkg/util.py": SUBPROCESS + NORM,
        **extras,
        "pytest.ini": f"[pytest]\naddopts = {addopts}\n",
    }
    assert (
        verdict(
            base, {"pkg/util.py": SUBPROCESS + FIXED}, ["pkg/util.py"], {"tests/test_n.py": TEST}
        )
        == "ACCEPTED"
    )

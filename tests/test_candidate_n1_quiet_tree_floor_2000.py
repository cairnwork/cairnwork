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
def test_argparse_alias_clusters_and_argfiles_refuse(addopts: str) -> None:
    assert _check({"pytest.ini": f"[pytest]\naddopts = {addopts}\n"}).startswith("REFUSED")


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
def test_unsupported_or_indirect_pytest_configuration_refuses(path: str, content: str) -> None:
    assert _check({path: content}).startswith("REFUSED"), (path, content)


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
def test_non_python_text_tripwire_covers_every_tree_location(path: str, content: str) -> None:
    assert _check({path: content}).startswith("REFUSED"), path


def test_large_non_python_file_refuses() -> None:
    assert _check({"data.bin": b"x" * 1_000_001}).startswith("REFUSED")


def test_tox_split_environment_setting_key_refuses() -> None:
    tox = "[testenv]\nset\n    env = PYTEST_ADDOPTS=--import-mode=importlib\n"
    assert _check({"tox.ini": tox}).startswith("REFUSED")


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

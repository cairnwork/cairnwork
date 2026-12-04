"""#2045 D2: the directories a candidate tree adds to the import path."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from cairnwork.candidate_added_roots import ImportRoots, import_roots


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, files: dict[str, str | tuple[str, str]]) -> tuple[Path, str]:
    """Writes ``files`` (a ``("link", target)`` value is a symlink) and commits them."""
    repo = tmp_path / "repo"
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
    for name, body in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.is_symlink() or path.exists():
            path.unlink()
        if isinstance(body, tuple):
            path.symlink_to(body[1])
        else:
            path.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return repo, _git(repo, "rev-parse", "HEAD")


def _roots(tmp_path: Path, files: dict[str, str | tuple[str, str]]) -> ImportRoots:
    return import_roots(*_repo(tmp_path, files))


ARGS = "-o\npythonpath=vendor\n"


@pytest.mark.parametrize("flag", ["-k ", "-m ", ""])
def test_argfile_in_addopts_widens_and_names_its_roots(tmp_path: Path, flag: str) -> None:
    roots = _roots(
        tmp_path,
        {"pytest.ini": f"[pytest]\naddopts = {flag}@args.txt\n", "args.txt": ARGS},
    )
    assert roots.wide and "vendor" in roots.explicit


def test_missing_argfile_is_only_a_word(tmp_path: Path) -> None:
    assert not _roots(tmp_path, {"pytest.ini": "[pytest]\naddopts = -k @smoke\n"}).wide


ADDOPTS = [
    '["-k", "@args.txt"]',
    '"-k @args.txt"',
    '["-k=@args.txt"]',
    '["-k @args.txt"]',
    '["-m", "@args.txt"]',
    '["@args.txt"]',
    "['\"@args.txt\"']",
    '["-cfoo.ini"]',
    '["-ofoo=1"]',
    '["--rootdir", "x"]',
    '["--config-file=x.ini"]',
]


@pytest.mark.parametrize("table", ["tool.pytest.ini_options", "tool.pytest"])
@pytest.mark.parametrize("value", ADDOPTS)
def test_pyproject_addopts_forms_widen(tmp_path: Path, table: str, value: str) -> None:
    files = {"pyproject.toml": f"[{table}]\naddopts = {value}\n", "args.txt": ARGS}
    assert _roots(tmp_path, files).wide


def test_tox_posargs_argfile_widens(tmp_path: Path) -> None:
    tox = "[testenv]\ncommands = pytest {posargs:-k @args.txt}\n"
    assert _roots(tmp_path, {"tox.ini": tox, "args.txt": ARGS}).wide


def test_argfile_plugin_and_config_option(tmp_path: Path) -> None:
    files = {
        "pytest.ini": "[pytest]\naddopts = @args.txt\n",
        "args.txt": "-p\nplugx.sub\n",
    }
    assert "plugx" in _roots(tmp_path, files).plugins
    assert _roots(tmp_path, {"pytest.ini": "[pytest]\naddopts = -c ci.ini\n"}).wide


ENV = [
    {"tox.toml": '[env_run_base]\nset_env = { PYTHONPATH = "vendor" }\n'},
    {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = {toxinidir}/vendor\n"},
    {"pyproject.toml": '[tool.tox.env_run_base]\nset_env = { PYTHONPATH = "vendor" }\n'},
]


@pytest.mark.parametrize("files", ENV)
def test_pythonpath_set_by_tools_is_explicit(tmp_path: Path, files: dict[str, str]) -> None:
    roots = _roots(tmp_path, dict(files))
    assert "vendor" in roots.explicit and not roots.wide


WIDE = [
    {"tox.ini": '[testenv]\nsetenv =\n    PYTEST_ADDOPTS = -k "open\n'},
    {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = $HOME/x\n"},
    {"vendor.pth": "vendor\n"},
    {"sitecustomize.py": ""},
    {"pytest.ini": "[pytest\n"},
]


@pytest.mark.parametrize("files", WIDE)
def test_unknowable_trees_are_wide(tmp_path: Path, files: dict[str, str]) -> None:
    assert _roots(tmp_path, dict(files)).wide


def test_implicit_roots_follow_package_markers(tmp_path: Path) -> None:
    files = {
        "pkg/__init__.py": "",
        "pkg/tests/__init__.py": "",
        "pkg/tests/test_a.py": "",
        "other/test_b.py": "",
        "conftest.py": "",
    }
    roots = _roots(tmp_path, dict(files))
    assert roots.implicit == {"", "other"} and not roots.wide


def test_order_follows_effective_sys_path(tmp_path: Path) -> None:
    conf = '[tool.pytest.ini_options]\npythonpath = ["{}", "{}"]\n'
    a = _roots(tmp_path / "a", {"pyproject.toml": conf.format("src", "vendor")})
    b = _roots(tmp_path / "b", {"pyproject.toml": conf.format("vendor", "src")})
    assert a.explicit == b.explicit and a.order != b.order
    assert a.order.index("src") < a.order.index("vendor")


def test_test_commit_configs_and_import_paths_join_the_roots(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path, {"src/m.py": ""})
    _, head = _repo(tmp_path, {"pytest.ini": "[pytest]\npythonpath = vendor\n"})
    assert "vendor" not in import_roots(repo, base).explicit
    assert "vendor" in import_roots(repo, base, test_commit=head).explicit
    joined = import_roots(repo, base, import_paths=["./lib/", "src"])
    assert {"lib", "src"} <= joined.explicit and "lib" in joined.order

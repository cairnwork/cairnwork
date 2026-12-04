"""#2045 D2: the directories a candidate tree adds to the import path."""

from __future__ import annotations

import subprocess
from collections.abc import Mapping
from pathlib import Path

import pytest

import cairnwork
from cairnwork.candidate_added_roots import ImportRoots, import_roots


def _git(cwd: Path, *args: str) -> str:
    cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args]
    return subprocess.run(cmd, cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def _repo(tmp_path: Path, files: Mapping[str, str | tuple[str, str]]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
    for name, body in files.items():  # a ("link", target) value is a symlink
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        if isinstance(body, tuple):
            path.symlink_to(body[1])
        else:
            path.write_text(body)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return repo, _git(repo, "rev-parse", "HEAD")


def _roots(tmp_path: Path, files: dict) -> ImportRoots:
    return import_roots(*_repo(tmp_path, dict(files)))


PYPROJECT = '[tool.pytest.ini_options]\npythonpath = ["{}"]\n'
ARGS = "-o\npythonpath=vendor\n"


OPTS = ["-k @args.txt", "-m @args.txt", "@args.txt", "@ARGS.TXT", '"@my args.txt"']
OPTS += ["--override-ini pythonpath=vendor", "--override-ini=pythonpath=Vendor"]


@pytest.mark.parametrize("opts", OPTS)
def test_argfile_in_addopts_widens_and_names_its_roots(tmp_path: Path, opts: str) -> None:
    files = {"pytest.ini": f"[pytest]\naddopts = {opts}\n", "args.txt": ARGS, "my args.txt": ARGS}
    roots = _roots(tmp_path, files)
    assert roots.wide and "vendor" in roots.explicit


def test_any_existing_argfile_widens_and_is_followed(tmp_path: Path) -> None:
    conf = "[pytest]\naddopts = @a.txt\n"
    quiet = _roots(tmp_path / "q", {"pytest.ini": conf, "a.txt": "-q\n"})
    nested = _roots(tmp_path / "n", {"pytest.ini": conf, "a.txt": "@b.txt\n", "b.txt": "-p\nx\n"})
    assert quiet.wide and nested.wide and nested.plugins == {"x"}


ADDOPTS = ['["-k", "@args.txt"]', '"-k @args.txt"', '["-k=@args.txt"]', '["-k @args.txt"]']
ADDOPTS += ['["-m", "@args.txt"]', '["@args.txt"]', "['\"@args.txt\"']", '["-cfoo.ini"]']
ADDOPTS += ['["-ofoo=1"]', '["--rootdir", "x"]', '["--config-file=x.ini"]']


@pytest.mark.parametrize("table", ["tool.pytest.ini_options", "tool.pytest"])
@pytest.mark.parametrize("value", ADDOPTS)
def test_pyproject_addopts_forms_widen(tmp_path: Path, table: str, value: str) -> None:
    files = {"pyproject.toml": f"[{table}]\naddopts = {value}\n", "args.txt": ARGS}
    assert _roots(tmp_path, files).wide


def test_argfile_plugin(tmp_path: Path) -> None:
    files = {"pytest.ini": "[pytest]\naddopts = @args.txt\n", "args.txt": "-p\nplugx.sub\n"}
    assert "plugx" in _roots(tmp_path, files).plugins


ENV = [
    {"pytest.ini": "[pytest]\npythonpath = alias\n", "vendor/a": "", "alias": ("link", "vendor")},
    {"pytest.ini": "[pytest]\npythonpath = Vendor\n"},
]


@pytest.mark.parametrize("files", ENV)
def test_pythonpath_set_by_tools_is_explicit(tmp_path: Path, files: dict) -> None:
    roots = _roots(tmp_path, files)
    assert "vendor" in roots.explicit and not roots.wide


WIDE = [
    {"tox.ini": '[testenv]\nsetenv =\n    PYTEST_ADDOPTS = -k "open\n'},
    {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = $HOME/x\n"},
    {"tox.ini": "[testenv]\ncommands = pytest {posargs:-k @args.txt}\n", "args.txt": ARGS},
    {"pytest.ini": "[pytest]\naddopts = -c ci.ini\n"},
    {"vendor.pth": "vendor\n"},
    {"sitecustomize.py": ""},
    {"pytest.ini": "[pytest\n"},
    {"pytest.ini": "[pytest]\npythonpath = alias\n", "alias": ("link", "/usr/lib")},
    {"pytest.ini": "[pytest]\npythonpath = alias\n", "alias": ("link", "../../outside")},
    {"pytest.ini": "[pytest]\npythonpath = ../x\n"},
    {"pyproject.toml": "[tool.pytest.ini_options]\naddopts = [1]\n"},
    {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = /opt/x\n"},
    {"tox.ini": "[testenv]\nsetenv =\n    file|.env\n"},
    {"tox.ini": "[base]\nsetenv = PYTHONPATH=vendor\n[testenv]\nsetenv = {[base]setenv}\n"},
    {"pyproject.toml": '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\ncommands = pytest @a\n"""'},
    {"tox.ini": "[testenv]\ncommands = python -mpytest @a\n"},
    {"tox.ini": "[testenv]\ncommands = sh -c 'pytest -q'\n"},
    {"tox.ini": "[testenv]\ncommands_pre = pytest @a\n"},
    {"tox.toml": '[env_run_base]\ncommands = [["pytest", "@a"]]\n'},
    {"pytest.ini": "[pytest]\npython_files = check_*.py\n", "tests/check_a.py": ""},
    {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n"},
]


@pytest.mark.parametrize("files", WIDE)
def test_unknowable_trees_are_wide(tmp_path: Path, files: dict) -> None:
    assert _roots(tmp_path, {**files, "a": "-q\n"}).wide


SETUP = "[tool:pytest]\npythonpath = b\n"
PICK = [
    ({"vendor/pytest.ini": "[pytest]\npythonpath = .\naddopts = -c x\n"}, set()),
    ({"pytest.ini": "[pytest]\npythonpath = a\n", "pyproject.toml": PYPROJECT.format("b")}, {"a"}),
    ({"pyproject.toml": "", "tox.ini": "[tox]\n", "setup.cfg": SETUP}, {"b"}),
    ({"tests/pytest.ini": "[pytest]\npythonpath = lib\n", "tests/test_a.py": ""}, {"tests/lib"}),
    ({"pytest.ini": "[pytest]\naddopts = -k @smoke -ra -p no:cacheprovider\n"}, set()),
    ({"pytest.ini": "[pytest]\ntestpaths = tests\nmarkers =\n    slow: slow tests\n"}, set()),
    ({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-x", "--tb=short"]\n'}, set()),
]


@pytest.mark.parametrize(("files", "expected"), PICK)
def test_only_the_config_pytest_picks_is_read(tmp_path: Path, files: dict, expected: set) -> None:
    roots = _roots(tmp_path, files)
    assert set(roots.explicit) == expected and not roots.wide and not roots.plugins


def test_implicit_roots_follow_package_markers(tmp_path: Path) -> None:
    files = {"pkg/__init__.py": "", "pkg/tests/__init__.py": "", "pkg/tests/test_a.py": ""}
    roots = _roots(tmp_path, {**files, "other/test_b.py": "", "conftest.py": ""})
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
    joined = import_roots(repo, base, import_paths=["./lib/", "src", "../x", "/abs"])
    assert joined.explicit == {"lib", "src"} and not joined.wide
    assert import_roots(repo, base, test_commit=head, import_paths=["lib"]).order == (
        "vendor",
        "lib",
    )


def test_no_verdict_reads_the_new_roots_yet() -> None:
    """A reader only: no other module imports it, so no verdict moves until it is wired in."""
    new = ("candidate_added_roots", "candidate_added_writers")
    py = Path(cairnwork.__file__).parent.rglob("*.py")
    assert [p.name for p in py if p.stem not in new and any(n in p.read_text() for n in new)] == []

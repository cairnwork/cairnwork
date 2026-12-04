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


def _repo(tmp_path: Path, files: Mapping[str, str | bytes | tuple[str, str]]) -> tuple[Path, str]:
    repo = tmp_path / "repo"
    if not (repo / ".git").exists():
        repo.mkdir(parents=True, exist_ok=True)
        _git(repo, "init", "-q")
    for name, body in files.items():  # a ("link", target) value is a symlink
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.unlink(missing_ok=True)
        if body == ("gitlink", ""):  # a submodule entry, added below
            continue
        if isinstance(body, tuple):
            path.symlink_to(body[1])
        elif isinstance(body, bytes):
            path.write_bytes(body)
        else:
            path.write_text(body)
    _git(repo, "add", "-A")
    for name in (n for n, body in files.items() if body == ("gitlink", "")):
        _git(repo, "update-index", "--add", "--cacheinfo", f"160000,{'1' * 40},{name}")
    _git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return repo, _git(repo, "rev-parse", "HEAD")


def _roots(tmp_path: Path, files: dict) -> ImportRoots:
    return import_roots(*_repo(tmp_path, dict(files)))


PYPROJECT = '[tool.pytest.ini_options]\npythonpath = ["{}"]\n'
CASED = ("SETENV", "SetEnv", "COMMANDS")
BADNAMES = ("tox.ini", "tox.toml", "setup.cfg", "pyproject.toml", "pytest.ini")
IMPORT_MODE = ("--import-mode=importlib", "--import-mode importlib", "--Import-Mode=importlib")
SUB = {"sub/pytest.ini": "[pytest]\naddopts = @a.txt\n", "sub/test_a.py": ""}
ARGS = "-o\npythonpath=vendor\n"


OPTS = ["-k @args.txt", "-m @args.txt", "@args.txt", "@ARGS.TXT", '"@my args.txt"']
OPTS += ["--override-ini pythonpath=vendor", "--override-ini=pythonpath=Vendor"]
OPTS += ["-o PYTHONPATH=vendor"]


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


@pytest.mark.parametrize("opts", ["-p PlugX.sub", "-qpplugx", "@args.txt"])
def test_plugin_names(tmp_path: Path, opts: str) -> None:
    files = {"pytest.ini": f"[pytest]\naddopts = {opts}\n", "args.txt": "-p\nplugx.sub\n"}
    assert _roots(tmp_path, files).plugins == {"plugx"}


LEGACY = '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\n{}\n"""\n'
ENV = [
    {"tox.toml": '[env_run_base]\nset_env = { PYTHONPATH = "vendor" }\n'},
    {"tox.ini": "[testenv]\nsetenv =\n    PYTHONPATH = {toxinidir}/vendor\n"},
    {"pyproject.toml": '[tool.tox.env_run_base]\nset_env = { PYTHONPATH = "vendor" }\n'},
    {"pytest.ini": "[pytest]\npythonpath = alias\n", "vendor/a": "", "alias": ("link", "vendor")},
    {"pytest.ini": "[pytest]\npythonpath = Vendor\n"},
    {"tox.ini": "[testenv]\nsetenv =\n    py311: PYTHONPATH = vendor\n"},
    {"pyproject.toml": LEGACY.format("setenv = PYTHONPATH=vendor")},
    {"tox.toml": '[env_base.x]\nset_env = { PYTHONPATH = "vendor" }\n'},
]


@pytest.mark.parametrize("files", ENV)
def test_pythonpath_set_by_tools_is_explicit(tmp_path: Path, files: dict) -> None:
    roots = _roots(tmp_path, files)
    assert "vendor" in roots.explicit and not roots.wide


POSARGS = ["-o pythonpath=vendor", "--override-ini=pythonpath=vendor", "-c x.ini", "--rootdir=x"]
POSARGS_TOML = '[env_run_base]\ncommands = [["pytest", {replace="posargs", default=["-c", "x"]}]]'
BADENV = [
    "PYTEST_PLUGINS=plugx",
    "PYTHONHOME=x",
    "PYTHONUSERBASE=x",
    "PYTHONSTARTUP=x",
    "FOO={env:X:y}",
    "PYTEST_ADDOPTS=-p {env:P:plugx}",
    "PYTHONPATH=a;vendor",
]
BADCMD = [
    "sh -c 'pytest -p plugx'",
    "python -c 'import pytest'",
    "pytest -p {env:P:plugx}",
    "pytest {posargs}",
    "pytest []",
    "{envpython} -m pytest",
]
BADCD = ["/abs", "../x", "{envtmpdir}"]
TOX_PLUGS = [
    "[testenv]\ncommands = pytest {posargs:-p plugx}\n",
    "[testenv]\ncommands = py.test -p plugx\n",
    "[testenv]\ncommands = python -Impytest -p plugx\n",
    "[testenv]\ncommands = pytest-3 -p plugx\n",
]
TOX_TOML = [
    'commands = [["pytest", {replace="posargs", default=["-p", "plugx"]}]]',
    'commands_pre = [["pytest", "-p", "plugx"]]',
    'commands_post = [["py.test", "-p", "plugx"]]',
]


@pytest.mark.parametrize(
    "files",
    [{"tox.ini": t} for t in TOX_PLUGS]
    + [{"tox.toml": f"[env_run_base]\n{t}\n"} for t in TOX_TOML],
)
def test_tox_plugins_are_read_exactly(tmp_path: Path, files: dict) -> None:
    roots = _roots(tmp_path, files)
    assert roots.plugins == {"plugx"} and not roots.wide


TOX_ROOTS = [
    ('[env_run_base]\nsetenv = { PYTHONPATH = "vendor" }\n', "tox.toml", "vendor"),
    ('[env_run_base]\nset_env = ["PYTHONPATH=vendor"]\n', "tox.toml", "vendor"),
    ("[testenv]\nsetenv =\n    PYTHONPATH = {tox_root}/vendor\n", "tox.ini", "vendor"),
    ("[testenv]\nchangedir = sub\nsetenv = PYTHONPATH=vendor\n", "tox.ini", "sub/vendor"),
    (
        '[env_run_base]\nchange_dir = "sub"\nset_env = { PYTHONPATH = "vendor" }\n',
        "tox.toml",
        "sub/vendor",
    ),
]


@pytest.mark.parametrize(("text", "name", "root"), TOX_ROOTS)
def test_tox_roots_follow_changedir(tmp_path: Path, text: str, name: str, root: str) -> None:
    roots = _roots(tmp_path, {name: text})
    assert root in roots.explicit and not roots.wide


WIDE = [
    {"tox.ini": "[testenv]\ncommands = pytest {posargs:-k @args.txt}\n", "args.txt": ARGS},
    {"pytest.ini": "[pytest]\naddopts = -c ci.ini\n"},
    {"vendor.pth": "vendor\n"},
    {"sitecustomize.py": ""},
    {"pytest.ini": "[pytest\n"},
    {"pytest.ini": "[pytest]\npythonpath = alias\n", "alias": ("link", "/usr/lib")},
    {"pytest.ini": "[pytest]\npythonpath = ../x\n"},
    {"pyproject.toml": "[tool.pytest.ini_options]\naddopts = [1]\n"},
    {"tox.ini": "[base]\nsetenv = PYTHONPATH=vendor\n[testenv]\nsetenv = {[base]setenv}\n"},
    {"pyproject.toml": '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\ncommands = pytest @a\n"""'},
    {"tox.toml": '[env_run_base]\ncommands = [["pytest", "@a"]]\n'},
    {"pytest.ini": "[pytest]\npython_files = check_*.py\n", "tests/check_a.py": ""},
    *({"tox.ini": f"[testenv]\ncommands = pytest {{posargs:{d}}}\n"} for d in POSARGS),
    {"tox.toml": POSARGS_TOML},
    {"tox.toml": '[env_run_base]\nset_env = { file = "e.env" }\n'},
    {"tox.toml": '[env_run_base]\nset_env = { PYTHONPATH = "a;vendor" }\n'},
    *({"tox.ini": f"[testenv]\nsetenv =\n    {s}\n"} for s in BADENV),
    *({"tox.ini": f"[testenv]\ncommands = {c}\n"} for c in BADCMD),
    *({"tox.ini": f"[testenv]\nchangedir = {d}\nsetenv = PYTHONPATH=vendor\n"} for d in BADCD),
    {"tox.ini": "commands = pytest\n"},
    {"pytest.ini": "[pytest]\naddopts = --doctest-modules\n"},
    *({"tox.ini": f"[testenv]\n{k} = PYTHONPATH=vendor @a\n"} for k in CASED),
    {"setup.cfg": "[testenv]\nsetenv = PYTHONPATH=vendor\n"},
    {"sub/tox.ini": "[testenv]\nsetenv = PYTHONPATH=vendor\n"},
    *({n: b"[x]\nsetenv = \xff\xfe\n"} for n in BADNAMES),
    {"tox.toml": b"x" * (20 << 20)},
    *({n: ("gitlink", "")} for n in ("tox.toml", "tox.ini", "setup.cfg")),
    {**SUB, "sub/a.txt": "-q\n"},
    {**SUB, "a.txt": "-q\n"},
    {"pytest.ini": "[pytest]\naddopts = -k 'x\n"},
    {"pytest.ini": "[pytest]\naddopts = @a0\n", **{f"a{i}": f"@a{i + 1}\n" for i in range(99)}},
    *({"pytest.ini": f"[pytest]\naddopts = @{n}\n"} for n in ("../args.txt", "/etc/args.txt")),
    {"pytest.ini": "[pytest]\nimport_mode = importlib\n"},
    *({"pytest.ini": f"[pytest]\naddopts = {o}\n"} for o in IMPORT_MODE),
    {"pytest.ini": "[pytest]\naddopts = @a.txt\n", "a.txt": "-o\nimport_mode=importlib\n"},
    {"pytest.ini": "[pytest]\naddopts = @a.txt\n", "a.txt": "@a.txt\n"},
]


@pytest.mark.parametrize("files", WIDE)
def test_unknowable_trees_are_wide(tmp_path: Path, files: dict) -> None:
    assert _roots(tmp_path, {**files, "a": "-q\n"}).wide


def test_override_key_is_pythonpath_only(tmp_path: Path) -> None:
    roots = _roots(tmp_path, {"pytest.ini": "[pytest]\naddopts = -o python_paths=vendor\n"})
    assert roots.wide and "vendor" not in roots.explicit


def test_python_m_pytest_plugin_is_read(tmp_path: Path) -> None:
    roots = _roots(tmp_path, {"tox.ini": "[testenv]\ncommands = python -mpytest -p plugx\n"})
    assert roots.plugins == {"plugx"}


REFS = [
    '[env_run_base]\ncommands = [{replace="ref", of=["env_run_base","extra"], extend=true}]\n'
    'extra = [["pytest","-p","plugx"]]\n',
    '[env_run_base]\ncommands = {replace="ref", of=["env_run_base","extra"]}\n'
    'extra = [["pytest","-p","plugx"]]\n',
    '[env_run_base]\ncommands_pre = {replace="ref", of=["env_run_base","extra"]}\n'
    'extra = [["pytest","-p","plugx"]]\n',
    '[env.x]\ncommands = [{replace="ref", of=["env","y","cmds"], extend=true}]\n'
    '[env.y]\ncmds = [["pytest","-p","plugx"]]\n',
    "[env_run_base]\ncommands = {a = 1}\n",
    "[env_run_base]\ncommands = 3\n",
    '[env_run_base]\ncommands = [[{replace="ref", of=["extra"]}]]\nextra = ["pytest"]\n',
]


@pytest.mark.parametrize("text", REFS)
def test_tox_toml_refs_and_tables_in_commands_widen(tmp_path: Path, text: str) -> None:
    assert _roots(tmp_path, {"tox.toml": text}).wide


CWD_ROOTS = [
    (
        "[testenv]\nchangedir =\n    py311: sub\nsetenv = PYTHONPATH=vendor\n",
        "tox.ini",
        "sub/vendor",
    ),
    ("[testenv]\nchangedir = sub\ncommands = python -m pytest\n", "tox.ini", "sub"),
    ("[testenv]\nchangedir = sub\ncommands = coverage run -m pytest\n", "tox.ini", "sub"),
    (
        '[env_run_base]\nchange_dir = "sub"\ncommands = [["python","-m","pytest"]]\n',
        "tox.toml",
        "sub",
    ),
    ("[testenv]\nchangedir = sub\nsetenv = PYTHONPATH=:vendor\n", "tox.ini", "sub"),
    ("[testenv]\nchangedir = sub\nsetenv = PYTHONPATH=vendor:\n", "tox.ini", "sub"),
    ("[testenv]\nchangedir = sub\nsetenv = PYTHONPATH=a::b\n", "tox.ini", "sub"),
]


@pytest.mark.parametrize(("text", "name", "root"), CWD_ROOTS)
def test_changedir_is_read_or_widens(tmp_path: Path, text: str, name: str, root: str) -> None:
    roots = _roots(tmp_path, {name: text})
    assert roots.wide or root in roots.explicit
    assert not any("\n" in r or ":" in r for r in roots.explicit)


PIN_WIDE = [
    {"tox.ini": "[testenv]\nsetenv =\n    file|.env\n"},
    {"tox.ini": "[testenv]\nsetenv = PYTEST_ADDOPTS=@a.txt\n", "a.txt": "-q\n"},
    {"tox.toml": '[env_run_base]\ncommands = [["pytest", {replace="env", name="X"}]]\n'},
    {"tox.ini": "[testenv]\nchangedir = $X/y\nsetenv = PYTHONPATH=vendor\n"},
    {"tox.ini": "[testenv]\ncommands = pytest {posargs}\n"},
    {"tox.ini": "[testenv]\ncommands = {envpython} -m pytest\n"},
    {"tox.toml": '[env_run_base]\ncommands = [["pytest", {replace="posargs"}]]\n'},
]


@pytest.mark.parametrize("files", PIN_WIDE)
def test_pinned_shapes_stay_wide(tmp_path: Path, files: dict) -> None:
    assert _roots(tmp_path, files).wide


def test_ini_setenv_pytest_addopts_plugin_is_read(tmp_path: Path) -> None:
    roots = _roots(tmp_path, {"tox.ini": "[testenv]\nsetenv = PYTEST_ADDOPTS=-p plugx\n"})
    assert roots.plugins == {"plugx"} and not roots.wide


def test_ini_commands_pre_is_read(tmp_path: Path) -> None:
    roots = _roots(tmp_path, {"tox.ini": "[testenv]\ncommands_pre = pytest -p plugx\n"})
    assert roots.plugins == {"plugx"} and not roots.wide


def test_ini_commands_post_is_read(tmp_path: Path) -> None:
    roots = _roots(
        tmp_path, {"tox.ini": "[testenv]\ncommands_post = pytest -o pythonpath=vendor\n"}
    )
    assert roots.wide or "vendor" in roots.explicit


SETUP = "[tool:pytest]\npythonpath = b\n"
PICK = [
    ({"vendor/pytest.ini": "[pytest]\npythonpath = .\naddopts = -c x\n"}, set()),
    ({"pytest.ini": "[pytest]\npythonpath = a\n", "pyproject.toml": PYPROJECT.format("b")}, {"a"}),
    ({"pyproject.toml": "", "tox.ini": "[tox]\n", "setup.cfg": SETUP}, {"b"}),
    ({"tests/pytest.ini": "[pytest]\npythonpath = lib\n", "tests/test_a.py": ""}, {"tests/lib"}),
    ({"pytest.ini": "[pytest]\naddopts = -k @smoke -ra -p no:cacheprovider\n"}, set()),
    ({"tox.ini": "[testenv]\ncommands =\n    cp -pr data build\n    pytest -q -W error\n"}, set()),
    ({"pytest.ini": "[pytest]\ntestpaths = tests\nmarkers =\n    slow: slow tests\n"}, set()),
    ({"pyproject.toml": '[tool.pytest.ini_options]\naddopts = ["-x", "--tb=short"]\n'}, set()),
]


@pytest.mark.parametrize(("files", "expected"), PICK)
def test_only_the_config_pytest_picks_is_read(tmp_path: Path, files: dict, expected: set) -> None:
    roots = _roots(tmp_path, files)
    assert set(roots.explicit) == expected and not roots.wide and not roots.plugins


def test_implicit_roots_follow_package_markers(tmp_path: Path) -> None:
    files = {"pkg/__init__.py": "", "pkg/tests/__init__.py": "", "pkg/tests/test_a.py": ""}
    roots = _roots(
        tmp_path, {**files, "other/test_b.py": "", "conftest.py": "", "sub/conftest.py": ""}
    )
    assert roots.implicit == {"", "other", "sub"} and not roots.wide


def test_order_follows_effective_sys_path(tmp_path: Path) -> None:
    conf = '[tool.pytest.ini_options]\npythonpath = ["{}", "{}"]\n'
    a = _roots(tmp_path / "a", {"pyproject.toml": conf.format("src", "vendor")})
    b = _roots(tmp_path / "b", {"pyproject.toml": conf.format("vendor", "src")})
    assert a.explicit == b.explicit and a.order != b.order
    assert a.order.index("src") < a.order.index("vendor")


def test_test_commit_configs_and_import_paths_join_the_roots(tmp_path: Path) -> None:
    repo, base = _repo(tmp_path, {"src/m.py": ""})
    conf = "[pytest]\npythonpath = alias\n"
    _, head = _repo(tmp_path, {"pytest.ini": conf, "vendor/a": "", "alias": ("link", "vendor")})
    assert "vendor" not in import_roots(repo, base).explicit
    assert {"alias", "vendor"} <= import_roots(repo, base, test_commit=head).explicit
    joined = import_roots(repo, base, import_paths=["./lib/", "src", "../x", "/abs"])
    assert joined.explicit == {"lib", "src"} and not joined.wide
    order = import_roots(repo, base, test_commit=head, import_paths=["lib"]).order
    assert order[:2] == ("alias", "lib")


def test_no_verdict_reads_the_new_roots_yet() -> None:
    """A reader only: no other module imports it, so no verdict moves until it is wired in."""
    new = ("candidate_added_roots", "candidate_added_writers")
    py = Path(cairnwork.__file__).parent.rglob("*.py")
    assert [p.name for p in py if p.stem not in new and any(n in p.read_text() for n in new)] == []

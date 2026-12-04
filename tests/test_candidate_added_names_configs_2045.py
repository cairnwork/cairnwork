"""#2045 step 2b: names from config sections, command lines, argfiles and symlinks (D3)."""

import posixpath

import pytest

from cairnwork.candidate_added_names import reached_names
from tests.test_candidate_added_names_2045 import DOC, DOCG, INI, OS, PY, RUN, SUB, B, P, T
from tests.test_candidate_stdlib_root_1829 import _git

TOX, SCRIPT = "[testenv]\ncommands", {"tools/run.py": "import zzmod\n"}
NAMED = {
    "X1q-subprocess-dash-m-string": {B: SUB},
    "X1q-shell-string-dash-m": {B: f"{RUN}'python3 -m zzmod', shell=True)\n"},
    "R3h-doctest-glob-readme-txt": {INI: "[pytest]\ndoctest_glob=*.txt", "README.txt": DOC},
    "dash-m-glued": {B: f"{RUN}[sys.executable, '-mzzmod'])\n"},
    "dash-m-after-flags": {B: f"{RUN}[sys.executable, '-Im', 'zzmod'])\n"},
    "dash-m-variable-head": {B: f"PY = sys.executable\n{RUN}[PY, '-m', 'zzmod'])\n"},
    "dash-m-wrapper": {B: f"{RUN}['uv', 'run', 'python', '-m', 'zzmod'])\n"},
    "dash-m-after-cd": {B: f"{RUN}'cd sub && python -m zzmod', shell=True)\n"},
}
PLUG = {
    "A1h-tox-command-dash-p": {"tox.ini": "[testenv]\ncommands = pytest -p plugx\n"},
    "A1i-nox-dash-p": {"noxfile.py": f"def t(session):\n    session.run('pytest', {P})\n"},
    "B1a-env-addopts-tox": {"tox.ini": "[testenv]\nsetenv = PYTEST_ADDOPTS=-p plugx\n"},
    "B1b-env-plugins-tox": {"tox.ini": "[testenv]\nsetenv = PYTEST_PLUGINS=plugx\n"},
    "entry-point-pytest11": {PY: '[project.entry-points.pytest11]\nx = "plugx.m"\n'},
    "X1r-python-m-pytest-dash-p": {B: f"{RUN}[sys.executable, '-m', 'pytest', {P}])\n"},
    "env-dict-addopts": {B: f"{RUN}['pytest'], env={{'PYTEST_ADDOPTS': '-p plugx'}})\n"},
    "tox-toml-commands": {"tox.toml": f"[env_run_base]\ncommands = [['pytest', {P}]]\n"},
    "setup-py-literal-pytest11": {"setup.py": "setup(entry_points={'pytest11': ['x = plugx.m']})"},
    "entry-point-setup-cfg": {"setup.cfg": "[options.entry_points]\npytest11 =\n    x = plugx.m\n"},
    "tox-uv-run": {"tox.ini": f"{TOX} = uv run pytest -p plugx\n"},
    "tox-coverage-m": {"tox.ini": f"{TOX} = coverage run -m pytest -p plugx\n"},
    "tox-poetry": {"tox.ini": f"{TOX} = poetry run pytest -p plugx\n"},
    "tox-continuation": {"tox.ini": f"{TOX} = pytest \\\n    -p plugx\n"},
    "tox-posargs-default": {"tox.ini": f"{TOX} = pytest {{posargs:-p plugx}}\n"},
    "tox-commands-pre": {"tox.ini": "[testenv]\ncommands_pre = pytest -p plugx\n"},
    "tox-set-env": {"tox.ini": "[testenv]\nset_env = PYTEST_PLUGINS=plugx\n"},
    "override-ini-addopts": {"tox.ini": f"{TOX} = pytest -o addopts='-p plugx'\n"},
    "shell-env-prefix": {B: f"{RUN}'PYTEST_PLUGINS=plugx pytest', shell=True)\n"},
    "shell-cd-and": {B: f"{RUN}'cd x && pytest -p plugx', shell=True)\n"},
    "M12-env-dict": {B: f"{OS}{RUN}['pytest'], env=dict(os.environ, PYTEST_PLUGINS='plugx'))"},
    "M24-env-plugins-list": {"tox.ini": "[testenv]\nsetenv = PYTEST_PLUGINS=a,plugx\n"},
    "K1m-argfile-with-plugin": {INI: "[pytest]\naddopts = @a.txt\n", "a.txt": "-p\nplugx\n"},
    "M07-argfile-self-reference": {INI: "[pytest]\naddopts=@a.txt", "a.txt": "@a.txt\n-p plugx"},
}
X = {"x/py": "import zzmod\n", "x/ini": "[pytest]\naddopts = -p plugx\n", "x/doc": DOC}
CP = {
    "tox-commands": {"tox.ini": "[testenv]\ncommands = cp -pr a b\n"},
    "subprocess-argv": {B: f"{RUN}['cp', '-pr', 'a', 'b'])\nsubprocess.run('cp -pr a')\n"},
    "nested-unselected-config": {INI: "[pytest]\n", "sub/pytest.ini": "[pytest]\naddopts=-p plugx"},
    "plain-pyproject-and-tox": {PY: "[project]\nname = 'x'\n", "tox.ini": "[tox]\nenvlist = a\n"},
    "unread-symlink": {**X, "docs/logo.svg": ("link", "x/py")},
}
OPEN = {
    "M06-unparsable-ini": {"tox.ini": "[testenv\ncommands = x\n"},
    "argfile-missing": {INI: "[pytest]\naddopts = @gone.txt\n"},
}
LINKS = {
    "test": {"tests/test_link.py": ("link", "x/py")},
    "conftest": {"tests/conftest.py": ("link", "x/py")},
    "pytest-ini": {INI: ("link", "x/ini")},
    "tox-ini": {"tox.ini": ("link", "x/ini")},
    "pyproject": {PY: ("link", "x/ini")},
    "noxfile": {"noxfile.py": ("link", "x/py")},
    "doctest-file": {**DOCG, "docs/g.rst": ("link", "x/doc")},
    "imported-module": {B: "import helpera\n", "helpera.py": ("link", "x/py")},
    "argfile": {INI: "[pytest]\naddopts = @a.txt\n", "a.txt": ("link", "x/ini")},
}
FD = (
    "import subprocess\nfrom unittest import mock\nimport pytest\n\n\ndef test_x(tmp_path, m):\n"
    "    subprocess.run(['git', '-C', f'{tmp_path}', 'status'])\n    print(f'{tmp_path}')\n"
    "    subprocess.run(['git', 'commit', '-m', f'msg {tmp_path}'])\n"
    "    mock.patch('x.y', f'{tmp_path}')\n    pytest.fail(f'truncated {1}')\n"
    "    mock.patch.object(m, 'X', f'{tmp_path}')\n"
)
NAMED |= {"python-script-file": {B: f"{RUN}[sys.executable, '-u', 'tools/run.py'])\n", **SCRIPT}}
WIDE = {
    "python-long-option": f"{RUN}[sys.executable, '--foo', '-m', 'zzmod'])\n",
    "python-dash-c": f"{RUN}[sys.executable, '-c', 'import zzmod'])\n",
    "python-stdin": f"{RUN}[sys.executable, '-'], input=b'import zzmod')\n",
    "python-bare-dash-m": f"{RUN}[sys.executable, '-m'])\n",
    "variable-head-dash-p": "import subprocess\n\n\ndef t(pt):\n"
    "    subprocess.run([pt, '-p', 'x'])\n",
}


def _reached(tmp_path, files):
    """``("link", path)`` stores a symlink to that repo path."""
    repo = tmp_path / "repo"
    for rel, data in {"tests/test_a.py": T, "app/__init__.py": "", **files}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        if isinstance(data, tuple):
            (repo / rel).symlink_to(posixpath.relpath(data[1], posixpath.dirname(rel) or "."))
        else:
            (repo / rel).write_text(data)
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "c"]):
        _git(repo, *args)
    return reached_names(repo, _git(repo, "rev-parse", "HEAD"))


@pytest.mark.parametrize("files", list(NAMED.values()), ids=list(NAMED))
def test_a_module_name_a_command_line_or_config_runs_is_named(tmp_path, files):
    assert "zzmod" in _reached(tmp_path, files).named


@pytest.mark.parametrize("files", list(PLUG.values()), ids=list(PLUG))
def test_a_config_or_command_plugin_name_is_strict_and_not_a_conftest_plugin(tmp_path, files):
    got = _reached(tmp_path, files)
    assert "plugx" in got.strict and "plugx" not in got.conftest_plugins


@pytest.mark.parametrize("files", list(CP.values()), ids=list(CP))
def test_a_dash_p_outside_a_pytest_command_line_is_not_strict(tmp_path, files):
    assert not (got := _reached(tmp_path, files)).strict and not got.strict_open
    assert got.dynamic_prefixes == ()


def test_f_strings_outside_module_name_positions_are_not_dynamic(tmp_path):
    got = _reached(tmp_path, {B: FD})
    assert got.dynamic_prefixes == () and "x" in got.named and not got.strict_open


@pytest.mark.parametrize("call", ["entry_points=eps()", "**{'entry_points': eps()}"])
def test_a_computed_setup_py_entry_point_table_leaves_strict_open(tmp_path, call):
    assert _reached(tmp_path, {"setup.py": f"import s\ns.setup({call})\n"}).strict_open


@pytest.mark.parametrize("files", list(OPEN.values()), ids=list(OPEN))
def test_a_config_or_argfile_that_cannot_be_read_leaves_strict_open(tmp_path, files):
    assert _reached(tmp_path, files).strict_open


@pytest.mark.parametrize("files", list(LINKS.values()), ids=list(LINKS))
def test_a_symlink_where_pytest_reads_source_is_open(tmp_path, files):
    got = _reached(tmp_path, {**X, **files})  # an argfile carries pytest options only
    assert got.strict_open and ("" in got.dynamic_prefixes or "a.txt" in files)


@pytest.mark.parametrize("text", list(WIDE.values()), ids=list(WIDE))
def test_a_python_or_variable_command_this_step_cannot_read_is_wide(tmp_path, text):
    got = _reached(tmp_path, {B: text})
    assert got.strict_open and "" in got.dynamic_prefixes

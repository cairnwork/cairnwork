"""#2045 step 2a: names the tests reach (D3) from Python source, read from git objects only;
config sections and command lines are wide here and read by step 2b."""

from importlib import metadata

import pytest

from cairnwork.candidate_added_names import matches_dynamic, reached_names
from tests.test_candidate_stdlib_root_1829 import _git

B, INI, PY, P = "tests/test_b.py", "pytest.ini", "pyproject.toml", "'-p', 'plugx'"
T, DOC = "import app.core\n\n\ndef test_x():\n    assert app.core\n", ">>> import zzmod\n"
RUN = "import subprocess, sys\nsubprocess.run("
SUB = f"{RUN}[sys.executable, '-m', 'zzmod'])\n"
IMP = "import importlib\nimportlib.import_module('zzmod.sub')\n__import__('zzmod')\n"
DOCG = {INI: "[pytest]\naddopts = --doctest-glob=*.rst\n"}
NAMED = {
    "X1t-mock-patch-string-target": {B: "from unittest import mock\nmock.patch('zzmod.f')\n"},
    "import-module-literal": {B: IMP},
    "monkeypatch-setattr-dotted": {B: "def test(monkeypatch):\n    monkeypatch.setattr('zzmod.f')"},
    "R3g-doctest-glob-rst": {**DOCG, "docs/guide.rst": DOC},
    "D1b-doctest-glob-any-suffix": {INI: "[pytest]\naddopts=--doctest-glob=*.dat", "x.dat": DOC},
    "D1n-doctest-from": {**DOCG, "docs/g.rst": ">>> from zzmod import f\n"},
    "transitive-through-app-module": {"app/core.py": "import zzmod\n"},
    "aliased-import-module": {B: "from importlib import import_module as im\nim('zzmod.sub')\n"},
    "aliased-patch": {B: "from unittest.mock import patch as p\n\n\ndef test():\n    p('zzmod.f')"},
}
PLUG = {
    "X1r-pytest-main-dash-p": {B: f"import pytest\npytest.main([{P}])\n"},
    "A1c-addopts-dash-p": {INI: "[pytest]\naddopts = -p plugx\n"},
    "A1k-native-pytest-toml": {"pytest.toml": "[pytest]\naddopts = '-p plugx'\n"},
    "env-os-environ": {"tests/conftest.py": "import os\nos.environ['PYTEST_PLUGINS'] = 'plugx'\n"},
    "pyproject-ini-options-list": {PY: f"[tool.pytest.ini_options]\naddopts = [{P}]\n"},
}
CP = {
    "env-name-alone": {B: "x = 'PYTEST_PLUGINS is unset'\nprint('-p plugx')\n"},
    "data-list-not-passed": {B: f"ARGS = ['pytest', {P}]\nCMD = 'pytest -p plugx'\n"},
    "docstring-and-assert-text": {B: '"""pytest -p plugx"""\nassert "pytest -p plugx"\n'},
    "env-dict-not-written": {B: "E = {'PYTEST_PLUGINS': 'plugx'}\nD = dict(PYTEST_ADDOPTS='-p x')"},
}
B6 = "import subprocess, sys\nm = 'zz' + 'mod'\nsubprocess.run([sys.executable, '-m', f'{m}'])\n"
B6B = "from unittest import mock\nn = 'zzmod'\nmock.patch(f'{n}.f')\n"
B6C = "import subprocess\nn = 'zzmod'\nsubprocess.run(f'python -m {n}', shell=True)\n"
B6D = "from importlib import import_module as im\nn = 'zzmod'\nim(f'{n}')\n"
NO = {INI: "[pytest]\naddopts = -p no:qqmod\n", "other/x.py": "import qqmod\n"}
DYN = "import importlib\nn = 'a'\nimportlib.import_module(f'mypkg.{n}')\n"


Z, OS = "import zzmod\n", "import os\n"
REL = {"tests/__init__.py": "", "tests/helpers.py": Z}
IMPL = "import importlib\nimportlib.import_module("
NAMED |= {
    "rel-from-dot-module": {**REL, B: "from .helpers import h\n"},
    "rel-from-dot-import": {**REL, B: "from . import helpers\n"},
    "rel-from-dotdot": {**REL, B: "from .. import helpers\n", "helpers.py": Z},
    "patch-target-keyword": {B: "from unittest import mock\nmock.patch(target='zzmod.f')\n"},
    "import-module-name-keyword": {B: f"{IMPL}name='zzmod')\n"},
    "dunder-import-name-keyword": {B: "__import__(name='zzmod')\n"},
    "import-module-package": {B: f"{IMPL}'.sub', 'zzmod')\n"},
    "assigned-alias": {B: "import importlib\nimp = importlib.import_module\nimp('zzmod')\n"},
    "doctest-continuation": {**DOCG, "docs/g.rst": ">>> from zzmod import (\n...   a,\n... b)"},
    "M20-docstring-doctest": {B: '"""\n>>> import zzmod\n"""\n'},
    "M26-executable-test": {B: ("exec", "import zzmod\n")},
    "M11-case-insensitive": {B: "import ZZMod\n"},
    "M14-default-txt-glob": {"tests/test_doc.txt": DOC},
}
PLUG |= {
    "pytest-main-args-keyword": {B: f"import pytest\npytest.main(args=[{P}])\n"},
    "pytest-main-alias": {B: f"import pytest as pt\npt.main([{P}])\n"},
    "pytest-main-from-import": {B: f"from pytest import main\nmain([{P}])\n"},
    "env-augmented": {B: f"{OS}os.environ['PYTEST_PLUGINS'] += ',plugx'\n"},
    "env-annotated": {B: f"{OS}os.environ['PYTEST_PLUGINS']: str = 'plugx'\n"},
    "M13-dash-p-equals": {INI: "[pytest]\naddopts = -p=plugx\n"},
}
OPEN = {
    "pytest-main-variable": {B: f"import pytest\nargs = [{P}]\npytest.main(args)\n"},
    "pytest-main-concat": {B: f"import pytest, sys\npytest.main([{P}] + sys.argv[1:])\n"},
    "M09-addopts-run-time": {B: f"{OS}os.environ['PYTEST_ADDOPTS'] = os.getenv('X')\n"},
}
B6S = {"join": "'.'.join(['zzmod', 'f'])", "replace": "'aa'.replace('aa', 'zzmod')"}
PASS = {
    "requests-patch": "import requests\nrequests.patch(url)\n",
    "client-patch-f-string": "def test(client, i):\n    client.patch(f'/items/{i}')\n",
    "httpx-patch": "import httpx\nhttpx.patch(u)\n",
    "session-patch": "def t(session, url):\n    session.patch(url)\n",
    "M04-monkeypatch-setattr-object": "def t(monkeypatch, o):\n    monkeypatch.setattr(o, 'a', 1)",
    "builtin-setattr": "setattr(None, 'a', 1)\n",
    "patch-object": "from unittest import mock\nmock.patch.object(target, 'name')\n",
}


def _commit(tmp_path, files):
    """``("exec", text)`` stores a 100755 file."""
    repo = tmp_path / "repo"
    for rel, data in {"tests/test_a.py": T, "app/__init__.py": "", **files}.items():
        kind, data = data if isinstance(data, tuple) else ("", data)
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(data)
        (repo / rel).chmod(0o755) if kind == "exec" else None
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "c"]):
        _git(repo, *args)
    return repo, _git(repo, "rev-parse", "HEAD")


def _reached(tmp_path, files):
    return reached_names(*_commit(tmp_path, files))


@pytest.mark.parametrize("files", list(NAMED.values()), ids=list(NAMED))
def test_a_literal_module_name_the_tests_reach_is_named(tmp_path, files):
    assert "zzmod" in _reached(tmp_path, files).named


@pytest.mark.parametrize("files", list(PLUG.values()), ids=list(PLUG))
def test_a_plugin_name_is_strict_and_not_a_conftest_plugin(tmp_path, files):
    got = _reached(tmp_path, files)
    assert "plugx" in got.strict and "plugx" not in got.conftest_plugins


def test_a_conftest_pytest_plugins_name_is_its_own_set_not_strict(tmp_path):
    got = _reached(tmp_path, {"tests/conftest.py": "pytest_plugins = ['plugx.fixtures']\n"})
    assert got.conftest_plugins == {"plugx"} and "plugx" not in got.strict


def test_a_disabled_plugin_and_an_unreached_import_are_not_names(tmp_path):
    got = _reached(tmp_path, NO)
    assert "qqmod" not in got.named | got.strict


B6X = [f"{IMPL}{B6S['join']})\n", f"{IMPL}{B6S['replace']})\n", "def (:\n"]
B6X += ["from unittest import mock\nmock.patch('/'.join(['zzmod', 'f']))\n"]
B6IDS = ["B6-m", "B6b-patch", "shell", "alias", "join", "replace", "M08-unparsable", "patch-join"]


@pytest.mark.parametrize("text", [B6, B6B, B6C, B6D, *B6X], ids=B6IDS)
def test_a_module_name_built_at_run_time_is_dynamic_without_bound(tmp_path, text):
    got = _reached(tmp_path, {B: text})
    assert matches_dynamic(got, "zzmod") and "" in got.dynamic_prefixes


def test_a_literal_prefix_bounds_a_dynamic_name(tmp_path):
    assert (got := _reached(tmp_path, {B: DYN})).dynamic_prefixes == ("mypkg.",)
    assert matches_dynamic(got, "mypkg") and not matches_dynamic(got, "mypkgx")


@pytest.mark.parametrize("files", list(CP.values()), ids=list(CP))
def test_a_dash_p_outside_a_pytest_command_line_is_not_strict(tmp_path, files):
    assert not (got := _reached(tmp_path, files)).strict and not got.strict_open


def test_AC5_the_gate_host_installed_packages_do_not_change_the_result(tmp_path, monkeypatch):
    repo, commit = _commit(tmp_path, {B: IMP})
    monkeypatch.setattr(metadata, "distributions", lambda: [][0])  # raises IndexError
    first = reached_names(repo, commit)
    fake = type("D", (), {"metadata": {"Name": "product"}, "requires": None})
    monkeypatch.setattr(metadata, "distributions", lambda: [fake()])
    assert reached_names(repo, commit) == first and "zzmod" in first.named


# reached only through a rebound name, a taken entry point, sh -c / python -c, ** or a handed
# environ: unseen; a ``python_paths`` key (pytest-pythonpath) or override: wide
OPEN |= {
    "rebound-pytest": {B: f"import pytest\npytest = __import__('x')\npytest.main([{P}])\n"},
    "taken-main": {B: f"import pytest\nm = pytest.main\nm([{P}])\n"},
    "sh-c": {B: f"{RUN}['sh', '-c', 'pytest -p plugx'])\n"},
    "python-c": {B: f"{RUN}[sys.executable, '-c', 'import pytest; pytest.main()'])\n"},
    "main-kwargs": {B: "import pytest\nkw = {}\npytest.main(**kw)\n"},
    "rebound-os": {B: "import os\nos = __import__('x')\nos.environ['PYTEST_PLUGINS'] = 'p'\n"},
    "environ-handed-on": {B: "import os\nf(os.environ)\n"},
    "python-paths-key": {INI: "[pytest]\npython_paths = src\n"},
    "python-paths-override": {INI: "[pytest]\naddopts = -o python_paths=src\n"},
}


@pytest.mark.parametrize("files", list(OPEN.values()), ids=list(OPEN))
def test_plugin_arguments_that_cannot_be_seen_leave_strict_open(tmp_path, files):
    assert _reached(tmp_path, files).strict_open


ANN = ["pytest_plugins: list[str] = ['plugx']", "pytest_plugins = []\npytest_plugins += ['plugx']"]


@pytest.mark.parametrize("text", ANN, ids=["annotated", "augmented"])
def test_annotated_and_augmented_pytest_plugins_are_conftest_plugins(tmp_path, text):
    assert "plugx" in _reached(tmp_path, {"tests/conftest.py": text}).conftest_plugins


@pytest.mark.parametrize("text", list(PASS.values()), ids=list(PASS))
def test_http_patch_calls_and_object_setattr_name_no_module(tmp_path, text):
    assert _reached(tmp_path, {B: text}).dynamic_prefixes == ()


M03 = ["'mypkg.' + n", "'mypkg.%s' % n", "f'mypkg.{n}'", "'mypkg.{}'.format(n)"]


@pytest.mark.parametrize("name", M03)
def test_M03_a_concatenated_or_formatted_name_keeps_its_literal_prefix(tmp_path, name):
    assert _reached(tmp_path, {B: f"{IMPL}{name})\n"}).dynamic_prefixes == ("mypkg.",)

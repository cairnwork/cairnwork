"""#2045 step 2b: import names the tree declares as requirements (D4), read from git only."""

from importlib import metadata

import pytest

from cairnwork.candidate_added_provided import provided_names
from tests.test_candidate_stdlib_root_1829 import _git

T = "import app.core\n\n\ndef test_x():\n    assert app.core\n"


def _commit(tmp_path, files):
    repo = tmp_path / "repo"
    for rel, text in {"tests/test_a.py": T, "app/__init__.py": "", **files}.items():
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        (repo / rel).write_text(text)
    _git(repo, "init", "-q")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "c")
    return repo, _git(repo, "rev-parse", "HEAD")


RENAMES = [("yaml", "pyyaml"), ("pil", "Pillow"), ("sklearn", "scikit-learn"), ("attr", "attrs")]
RENAMES += [("bs4", "beautifulsoup4"), ("jwt", "PyJWT"), ("pytest_cov", "pytest-cov")]


@pytest.mark.parametrize(("module", "dist"), RENAMES, ids=[m for m, _ in RENAMES])
def test_B2_a_renamed_distribution_provides_its_import_name(tmp_path, module, dist):
    toml = f'[project]\nname = "p"\ndependencies = ["{dist}>=1"]\n'
    assert module in provided_names(*_commit(tmp_path, {"pyproject.toml": toml})).declared


DECLARED = {
    "pyproject-optional": {"pyproject.toml": '[project.optional-dependencies]\nx = ["zz-mod"]\n'},
    "dependency-groups": {"pyproject.toml": '[dependency-groups]\ndev = ["zz.mod"]\n'},
    "poetry": {"pyproject.toml": '[tool.poetry.group.dev.dependencies]\nzz_mod = "*"\n'},
    "requirements": {"requirements-dev.txt": "# c\n-r base.txt\nzz_mod==1 ; python_version>'3'\n"},
    "setup-cfg": {"setup.cfg": "[options]\ninstall_requires =\n    zz-mod\n"},
    "setup-py": {
        "setup.py": "import s\ns.setup(name=N, long_description=r(), tests_require=['zz-mod'])"
    },
    "pipfile": {"Pipfile": '[dev-packages]\nzz-mod = "*"\n'},
    "uv-lock": {"uv.lock": '[[package]]\nname = "zz-mod"\nversion = "1"\n'},
    "pipfile-lock": {"Pipfile.lock": '{"default": {"zz-mod": {}}, "develop": {}}'},
    "tox-toml": {"tox.toml": '[env_run_base]\ndeps = ["-r r.txt", "zz-mod"]\n'},
    "pyproject-tool-tox": {"pyproject.toml": '[tool.tox.env.py]\ndeps = ["zz-mod"]\n'},
    "pyproject-legacy-tox": {
        "pyproject.toml": '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\ndeps = zz-mod\n"""\n'
    },
    "tox-deps": {"tox.ini": "[testenv]\ndeps =\n    zz-mod\n"},
}


@pytest.mark.parametrize("files", list(DECLARED.values()), ids=list(DECLARED))
def test_every_structured_dependency_file_declares_its_names(tmp_path, files):
    got = provided_names(*_commit(tmp_path, files))
    assert got.declared == {"zz_mod"} and not got.open


def test_the_project_own_name_is_not_a_dependency(tmp_path):
    toml = '[project]\nname = "product"\ndependencies = ["requests"]\n'
    toml += '[tool.poetry]\nname = "Other-Thing"\n'
    got = provided_names(*_commit(tmp_path, {"pyproject.toml": toml, "uv.lock": LOCK}))
    assert got.declared == {"requests"}


LOCK = '[[package]]\nname = "product"\n[[package]]\nname = "other-thing"\n'


BAD = {"bad-toml": {"pyproject.toml": "[project\n"}, "bad-json": {"Pipfile.lock": "{"}}
BAD["setup-py-not-literal"] = {"setup.py": "import s\ns.setup(install_requires=read())\n"}


@pytest.mark.parametrize("files", list(BAD.values()), ids=list(BAD))
def test_an_unreadable_dependency_file_is_open(tmp_path, files):
    assert provided_names(*_commit(tmp_path, files)).open


def test_AC5_the_gate_host_installed_packages_do_not_change_the_result(tmp_path, monkeypatch):
    repo, commit = _commit(tmp_path, {"pyproject.toml": '[project]\ndependencies = ["a"]\n'})

    monkeypatch.setattr(metadata, "distributions", lambda: [][0])  # raises IndexError
    first = provided_names(repo, commit)
    fake = type("D", (), {"metadata": {"Name": "product"}, "requires": None})
    monkeypatch.setattr(metadata, "distributions", lambda: [fake()])
    assert provided_names(repo, commit) == first
    assert first.declared == {"a"}

"""#2045 step 2b: requirements tox installs, for the environments a bare ``tox`` runs (D4)."""

import pytest

from cairnwork.candidate_added_provided import Provided, provided_names
from tests.test_candidate_added_provided_2045 import _commit

TOX = "[tox]\nenvlist = py311\n"
DECLARED = {
    "tox-toml": {"tox.toml": '[env_run_base]\ndeps = ["-r r.txt"]\n', "r.txt": "zz-mod\n"},
    "pyproject-tool-tox": {"pyproject.toml": '[tool.tox.env.py]\ndeps = ["zz-mod"]\n'},
    "pyproject-legacy-tox": {
        "pyproject.toml": '[tool.tox]\nlegacy_tox_ini = """\n[testenv]\ndeps = zz-mod\n"""\n'
    },
    "tox-deps": {"tox.ini": "[testenv]\ndeps =\n    zz-mod\n"},
    "tox-factor": {"tox.ini": "[testenv]\ndeps =\n    py311,!py312: zz-mod\n"},
    "tox-toxinidir": {"tox.ini": "[testenv]\ndeps = -r{toxinidir}/ci/t.txt", "ci/t.txt": "zz-mod"},
    "tox-r-and-name": {"tox.ini": "[testenv]\ndeps =\n zz-mod\n -r r.txt\n", "r.txt": "zz-mod"},
    "tox-project-itself": {"tox.ini": "[testenv]\ndeps =\n -e {toxinidir}[t]\n zz-mod\n"},
    "setup-cfg-tox": {"setup.cfg": "[tox:tox]\nenvlist = a\n[testenv:a]\ndeps = zz-mod\n"},
}


@pytest.mark.parametrize("files", list(DECLARED.values()), ids=list(DECLARED))
def test_tox_deps_of_a_selected_environment_are_declared(tmp_path, files):
    assert provided_names(*_commit(tmp_path, files)) == Provided(frozenset({"zz_mod"}), False)


EXACT = {
    "unused-env": {"tox.ini": TOX + "[testenv:py311]\ndeps = b\n[testenv:no]\ndeps = c"},
    "env-replaces-base": {"tox.ini": TOX + "[testenv]\ndeps = c\n[testenv:py311]\ndeps=b"},
    "other-env-factor": {"tox.ini": TOX + "[testenv]\ndeps =\n py312: c\n b\n"},
    "toml-unused-env": {"tox.toml": 'env_list = ["a"]\nenv.a.deps = ["b"]\nenv.n.deps = ["c"]'},
    "ini-metadata-name": {"tox.ini": "[metadata]\nname = b\n[testenv]\ndeps = b\n"},
    "setup-cfg-no-tox": {"setup.cfg": "[testenv]\ndeps = c\n", "requirements.txt": "b"},
}


@pytest.mark.parametrize("files", list(EXACT.values()), ids=list(EXACT))
def test_only_the_environments_a_bare_tox_runs_count(tmp_path, files):
    """Not an environment outside the list, a base ``deps`` an environment replaces, a factor
    of another environment, nor tox.ini ``[metadata]`` (only setup.cfg names the project)."""
    assert provided_names(*_commit(tmp_path, files)) == Provided(frozenset({"b"}), False)


BAD = {
    "r-missing": {"tox.ini": "[testenv]\ndeps = -r{toxinidir}/gone.txt\n"},
    "substitution": {"tox.ini": "[testenv]\ndeps = {[base]deps}\n[base]\ndeps = zz-mod\n"},
    "no-section": {"tox.ini": "deps = zz-mod\n"},
    "legacy-no-section": {"pyproject.toml": '[tool.tox]\nlegacy_tox_ini = "foo"\n'},
    "editable-sibling": {"tox.ini": "[testenv]\ndeps = -e ../sibling\n"},
    "generated-envlist": {"tox.ini": "[tox]\nenvlist = py3{10,11}\n[testenv]\ndeps = b\n"},
    "env-list-not-a-list": {"tox.toml": 'env_list = "py"\n'},
}


@pytest.mark.parametrize("files", list(BAD.values()), ids=list(BAD))
def test_a_tox_file_this_step_cannot_read_is_open(tmp_path, files):
    assert provided_names(*_commit(tmp_path, files)).open


BAD |= {"tox-vcs-deps": {"tox.ini": "[testenv]\ndeps =\n    git+https://x/y.git#egg=zz_mod\n"}}
GATE = {"tox.ini": TOX + "[testenv]\ndeps = b\n[testenv:lint]\ndeps = c\n"}
GATE |= {"pyproject.toml": '[project]\nname = "x"\n'}  # no [tool.tox]: not a tox file


@pytest.mark.parametrize("envs", [("lint",), ("py311,lint",), ("py311", "ALL"), None])
def test_an_environment_the_gate_runs_outside_the_list_or_unknown_is_open(tmp_path, envs):
    """``tox -e`` runs environments a bare tox does not; ``None``: the gate's are not known."""
    assert provided_names(*_commit(tmp_path, GATE), tox_envs=envs).open


@pytest.mark.parametrize("envs", [(), ("py311",)])
def test_environments_the_gate_runs_inside_the_list_are_read(tmp_path, envs):
    got = provided_names(*_commit(tmp_path, GATE), tox_envs=envs)
    assert got == Provided(frozenset({"b"}), False)


def test_unknown_environments_without_a_tox_config_change_nothing(tmp_path):
    files = {"requirements.txt": "b\n", "pyproject.toml": GATE["pyproject.toml"]}
    got = provided_names(*_commit(tmp_path, files), tox_envs=None)
    assert got == Provided(frozenset({"b"}), False)

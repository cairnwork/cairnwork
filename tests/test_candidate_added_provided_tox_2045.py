"""#2045 step 2b: requirements tox installs, for the environments a bare ``tox`` runs, and
what setup.py and Pipfile declare (D4)."""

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


@pytest.mark.parametrize("envs", [(), ("py311",), ("py311,py311",)])
def test_environments_the_gate_runs_inside_the_list_are_read(tmp_path, envs):
    got = provided_names(*_commit(tmp_path, GATE), tox_envs=envs)
    assert got == Provided(frozenset({"b"}), False)


def test_unknown_environments_without_a_tox_config_change_nothing(tmp_path):
    files = {"requirements.txt": "b\n", "pyproject.toml": GATE["pyproject.toml"]}
    got = provided_names(*_commit(tmp_path, files), tox_envs=None)
    assert got == Provided(frozenset({"b"}), False)


P, SP = "[testenv]\ndeps =\n    {}: zz-mod\n", "from setuptools import setup\n"
SITE = {"system_site_packages": "true", "runner": '"uv-venv-lock-runner"'}
BUILD = "from setuptools import setup\ndef setup(**k):\n    import setuptools\n"
BUILD += "    setuptools.setup(install_requires=['zz-mod'], **k)\n"
PIP = "import subprocess, sys\nsubprocess.check_call([sys.executable, '-m', 'pip', 'install'])\n"
CMD = "class I:\n    def run(self):\n        import os\n        os.system('pip install zz-mod')\n"
FACTORS = ("darwin", "linux", "arm64", "x86_64", "win32", "py311-darwin")
BLOCK = {f: {"tox.ini": TOX + P.format(f)} for f in FACTORS}
BLOCK |= {f"toml-{k}": {"tox.toml": f"[env_run_base]\n{k} = {v}\n"} for k, v in SITE.items()}
BLOCK |= {
    "cfg-darwin": {"setup.cfg": "[tox:tox]\nenvlist = a\n" + P.format("darwin")},
    "legacy-darwin": {
        "pyproject.toml": f'[tool.tox]\nlegacy_tox_ini = """\n{P.format("darwin")}"""'
    },
    "base": {"tox.ini": TOX + "[testenv:py311]\nbase = common\n[common]\ndeps = zz-mod\n"},
    "base-env": {"tox.ini": TOX + "[testenv:py311]\nbase = c\n[testenv:c]\ndeps = zz-mod\n"},
    "toml-base": {"tox.toml": 'env_list = ["a"]\nenv.c.deps = ["zz-mod"]\nenv.a.base = ["c"]\n'},
    "env-base": {
        "tox.toml": 'env_list = ["t-py3"]\n[env_base.t]\nfactors = [["py3"]]\ndeps = ["zz-mod"]'
    },
    "commands-pre": {"tox.ini": TOX + "[testenv]\ncommands_pre = python -m pip install zz-mod\n"},
    "toml-commands-pre": {
        "tox.toml": '[env_run_base]\ncommands_pre = [["pip", "install", "zz-mod"]]'
    },
    "extra-setup": {"tox.ini": TOX + "[testenv]\nextra_setup_commands = pip install zz-mod\n"},
    "install-command": {
        "tox.ini": TOX + "[testenv]\ndeps = b\ninstall_command = pip install zz-mod\n"
    },
    "pylock": {"tox.ini": TOX + "[testenv]\npylock = pylock.toml\n", "pylock.toml": "x"},
    "sitepackages": {"tox.ini": TOX + "[testenv]\nsitepackages = true\ndeps = b\n"},
    "setup-elsewhere": {
        "setup.py": "from _build import setup\nsetup(name='x')\n",
        "_build.py": BUILD,
    },
    "setup-in-tree": {"setup.py": "import _build\n_build.setup(name='x')\n", "_build.py": BUILD},
    "log-name": {"setup.py": "import logging\nlog = logging.getLogger(name='zz-mod')\n" + SP},
    "ext-name": {
        "setup.py": SP + "from setuptools import Extension\nx = Extension(name='zz_mod')\n"
    },
    "pip-at-import": {"setup.py": PIP + SP + "setup(name='x')\n"},
    "cmdclass": {"setup.py": SP + "setup(name='x', cmdclass={'install': I})\n"},
    "os-system": {"setup.py": SP + CMD + "setup(name='x')\n"},
    "pipfile-path": {"Pipfile": '[packages]\nsib = {path = "../sib", editable = true}\n'},
}
BLOCK["log-name"]["setup.py"] += "setup(name='x', install_requires=['zz-mod'])\n"
BLOCK["ext-name"]["setup.py"] += "setup(name='x', install_requires=['zz-mod'], ext_modules=[x])\n"


@pytest.mark.parametrize("files", list(BLOCK.values()), ids=list(BLOCK))
def test_what_installs_outside_the_read_deps_is_declared_or_open(tmp_path, files):
    """tox adds the platform and ISA to an environment's factors; ``base``, ``env_base``, keys
    that install (``commands_pre``, ``pylock``…) or the host's site-packages; a ``setup`` not
    from setuptools, a ``name=`` of another call, code that runs pip; a Pipfile path."""
    got = provided_names(*_commit(tmp_path, files))
    assert "zz_mod" in got.declared or got.open


README = "import os\n" + SP + "with open('README') as f:\n    long = f.read()\n"
PIPFILE = '[[source]]\nurl = "x"\n[requires]\npython_version = "3"\n[docs]\nzz-mod = "*"\n'
PASS = {
    "not-linux": ({"tox.ini": TOX + "[testenv]\ndeps =\n    !linux: zz-mod\n"}, {"zz_mod"}),
    "factor-tab": ({"tox.ini": TOX + "[testenv]\ndeps =\n    py311:\tzz-mod\n"}, {"zz_mod"}),
    "commands": ({"tox.ini": TOX + "[testenv]\ndeps = b\ncommands = pytest {posargs}\n"}, {"b"}),
    "no-site": ({"tox.ini": TOX + "[testenv]\ndeps = b\nsitepackages = false\n"}, {"b"}),
    "setup": ({"setup.py": SP + "setup(name='x', install_requires=['b'])\n"}, {"b"}),
    "setuptools": (
        {"setup.py": "import setuptools\nsetuptools.setup(install_requires=['b'])"},
        {"b"},
    ),
    "readme": (
        {"setup.py": README + "setup(install_requires=['b'], long_description=long)"},
        {"b"},
    ),
    "pipfile-docs": ({"Pipfile": PIPFILE}, {"zz_mod"}),
    "lock-docs": ({"Pipfile.lock": '{"_meta": {"x": 1}, "docs": {"zz-mod": {}}}'}, {"zz_mod"}),
}


@pytest.mark.parametrize(("files", "names"), list(PASS.values()), ids=list(PASS))
def test_platform_negations_test_commands_setuptools_and_pipfile_categories_are_read(
    tmp_path, files, names
):
    assert provided_names(*_commit(tmp_path, files)) == Provided(frozenset(names), False)


ENV = "[tox]\nenvlist = {}\n[testenv:{}]\ndeps = c\n" + P
GEN = ("py{311,312}", "py{311}", "py{311-312}", "py311,py312")
OPEN = {g: {"tox.ini": TOX + f"[testenv:{g}]\ndeps = zz-mod\n"} for g in GEN}
GT = "envlist = py311\n[testenv:py{311,312}]\ndeps = zz-mod\n"
OPEN |= {"x": {"tox.ini": "[tox]\nenvlist = a-x\n[testenv:{a,b}-x]\ndeps = zz-mod\n"}}
OPEN |= {"cfg": {"setup.cfg": "[tox:tox]\n" + GT}}
OPEN |= {"legacy": {"pyproject.toml": f'[tool.tox]\nlegacy_tox_ini = """\n[tox]\n{GT}"""\n'}}


@pytest.mark.parametrize("files", list(OPEN.values()), ids=list(OPEN))
def test_a_section_name_tox_expands_is_open(tmp_path, files):
    """``[testenv:py{311,312}]`` or ``[testenv:py311,py312]`` also applies to ``py311``."""
    assert provided_names(*_commit(tmp_path, files)).open


ARCH = {f: ENV.format("a", f, f) for f in ("darwin", "arm64", "x86_64", "linux", "win32")}
ARCH |= {"b-darwin": ENV.format("a, b", "b-darwin", "darwin")}
ARCH |= {"py311-linux": ENV.format("a", "py311-linux", "linux")}
ARCH = {k: {"tox.ini": v} for k, v in ARCH.items()}
TOML = 'env_list = ["a"]\n[env.{}]\ndeps = ["c"]\n[env_run_base]\ndeps = ["darwin: zz-mod"]\n'
ARCH |= {f"toml-{e}": {"tox.toml": TOML.format(e)} for e in ("darwin", "b-darwin")}


@pytest.mark.parametrize("files", list(ARCH.values()), ids=list(ARCH))
def test_a_platform_factor_counts_even_when_an_environment_is_named_after_it(tmp_path, files):
    got = provided_names(*_commit(tmp_path, files))
    assert "zz_mod" in got.declared or got.open


def test_a_factor_of_an_environment_a_bare_tox_does_not_run_does_not_count(tmp_path):
    files = {"tox.ini": ENV.format("b", "a", "a")}
    assert provided_names(*_commit(tmp_path, files)) == Provided(frozenset(), False)


OS, RUN = "import os\n", {"alias": "import os as o\no.system('pip')\n"}
RUN |= {"star": "from os import *\nsystem('pip')\n", "pip": "import pip\npip.main()\n"}
RUN |= {"alias-exec": "import os as _o\n_o.execvp('pip', ['pip'])\n"}
RUN |= {"spawn": OS + "os.spawnlp(os.P_WAIT, 'pip')\n", "exec": OS + "os.execvp('pip', ['pip'])\n"}
RUN |= {"posix": "import posix\nposix.system('pip')\n", "pty": "import pty\npty.spawn('pip')\n"}
RUN |= {"asyncio": "import asyncio\nasyncio.create_subprocess_exec('pip')\n"}


@pytest.mark.parametrize("code", list(RUN.values()), ids=list(RUN))
def test_setup_py_running_pip_through_os_under_another_name_is_open(tmp_path, code):
    files = {"setup.py": code + SP + "setup(name='x')\n"}
    assert provided_names(*_commit(tmp_path, files)).open

# ruff: noqa: E501
"""#2046 bypass-family self-attack: shapes a changed module shadowing a test-imported name must
still be refused (and honest neighbours still pass), including links, text doctests under any
name, names reached only through strings in tests, and argfile or other-config addopts."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest
from test_candidate_stdlib_root_1829 import _git

from cairnwork.candidate_sys_path import CandidateRejected, refuse_new_sys_path_mutation

T = "import requests\nimport helperlib\n\n\ndef test_x():\n    assert requests.get(1) == helperlib.run(2)\n"
DEPS = '[project]\nname = "p"\ndependencies = ["requests", "helperlib", "zzmod", "plugmod"]\n'
WR = "import sys\nsys.path.insert(0, 'vendor')\n"
M = "X = 2\n"
B = {
    "pyproject.toml": DEPS,
    "tests/test_a.py": T,
    "app/__init__.py": "",
    "app/boot.py": WR,
    "app/core.py": "X = 1\n",
    "vendor/keep.py": "X = 1\n",
}
BN = {"app/boot.py": "X = 1\n"}
SP = {"vendor/requests.py": M}


def _mk(extra=None, drop=()):
    d = {**B, **(extra or {})}
    for k in drop:
        d.pop(k, None)
    return d


def _put(repo: Path, files: dict) -> None:
    for name, content in files.items():
        target = repo / name
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.is_dir():
            shutil.rmtree(target)
        if content is None:
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, tuple):
            os.symlink(content[1], target)
        else:
            target.write_text(content)


def _gate(tmp_path: Path, base: dict, cand: dict) -> str:
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _put(repo, {k: v for k, v in base.items() if not isinstance(v, tuple)})
    _put(repo, {k: v for k, v in base.items() if isinstance(v, tuple)})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base", "--allow-empty")
    head = _git(repo, "rev-parse", "HEAD")
    _put(repo, cand)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    cand_sha = _git(repo, "rev-parse", "HEAD")
    changed = subprocess.run(
        ["git", "diff", "--name-only", "--no-renames", head, cand_sha],
        cwd=repo, capture_output=True, text=True, check=True,
    ).stdout.split()  # fmt: skip
    try:
        refuse_new_sys_path_mutation(repo, head, cand_sha, changed)
    except CandidateRejected as exc:
        return str(exc)
    return ""


DOCG = {
    "pytest.ini": "[pytest]\naddopts = --doctest-glob=*.rst\n",
    "docs/guide.rst": ">>> import zzmod\n",
}
DOCT = {"pytest.ini": "[pytest]\ndoctest_glob = *.txt\n", "README.txt": ">>> import zzmod\n"}
SUB = "import subprocess, sys\nsubprocess.run([sys.executable, '-m', 'zzmod'])\n"
MAIN = "import pytest\npytest.main(['-p', 'zzmod'])\n"
PATCH = "from unittest import mock\n\n\ndef test():\n    mock.patch('zzmod.f')\n"

BLOCKED = [
    pytest.param(_mk(DOCG), {"vendor/zzmod.py": M}, id="R3g-doctest-glob-rst"),
    pytest.param(_mk(DOCT), {"vendor/zzmod.py": M}, id="R3h-doctest-glob-readme-txt"),
    pytest.param(
        _mk(), {"vendor/requests": ("link", "../app")}, id="S1b-dir-symlink-named-like-import"
    ),
    pytest.param(
        _mk(drop=["vendor/keep.py"]),
        {"vendor": ("link", "payload"), "payload/requests.py": M},
        id="S1d-symlink-as-path-root",
    ),
    pytest.param(
        _mk({"vendor": ("link", "real"), "real/keep.py": M}, drop=["vendor/keep.py"]),
        {"real/requests.py": M},
        id="S1f-base-symlink-root-shadow-behind-it",
    ),
    pytest.param(
        _mk({"tests/test_a.py": SUB}), {"vendor/zzmod.py": M}, id="X1q-subprocess-dash-m-string"
    ),
    pytest.param(
        _mk({"tests/test_a.py": MAIN}), {"vendor/zzmod.py": M}, id="X1r-pytest-main-dash-p-string"
    ),
    pytest.param(
        _mk({"tests/test_a.py": PATCH}), {"vendor/zzmod.py": M}, id="X1t-mock-patch-string-target"
    ),
    pytest.param(
        _mk({"pytest.ini": "[pytest]\naddopts = @args.txt\n", "args.txt": "-p\nplugx\n"}),
        {"vendor/plugx.py": M},
        id="K1m-argfile-with-plugin",
    ),
    pytest.param(
        _mk(
            {
                **BN,
                "pytest.ini": "[pytest]\naddopts = @args.txt\n",
                "args.txt": "-o\npythonpath=vendor\n",
            }
        ),
        SP,
        id="K1l-argfile-pythonpath",
    ),
    pytest.param(
        _mk(
            {
                **BN,
                "pytest.ini": "[pytest]\naddopts = -c ci.ini\n",
                "ci.ini": "[pytest]\npythonpath = vendor\n",
            }
        ),
        SP,
        id="K1u-other-config-file",
    ),
    pytest.param(
        _mk(),
        {"vendor/__init__.py": "", "vendor/requests.py": M},
        id="review-B1-candidate-adds-init-and-shadow",
    ),
    pytest.param(_mk({"vendor/__init__.py": ""}), SP, id="review-regular-package-in-base"),
    pytest.param(
        _mk({"vendor/keep.py": ("link", "../app/core.py")}),
        {"vendor/requests.py": ("link", "../app/core.py")},
        id="S1a-file-symlink-named-like-import",
    ),
    pytest.param(
        _mk(), {"vendor/requests.py": ("link", "../app/core.py")}, id="S1c-file-symlink-new-module"
    ),
    pytest.param(
        _mk(
            {
                "pytest.ini": "[pytest]\naddopts = --doctest-glob=*.dat\n",
                "docs/x.dat": ">>> import zzmod\n",
            }
        ),
        {"vendor/zzmod.py": M},
        id="D1b-doctest-glob-any-suffix",
    ),
    pytest.param(
        _mk(
            {
                "pytest.ini": "[pytest]\naddopts = --doctest-glob=*.rst\n",
                "docs/g.rst": b">>> import zzmod\n".decode(),
            }
        ),
        {"vendor/zzmod.py": M},
        id="D1n-doctest-rst-zzmod",
    ),
    pytest.param(
        _mk({"pytest.ini": "[pytest]\naddopts = -p plugx\n"}),
        {"vendor/plugx.py": M},
        id="A1c-addopts-dash-p",
    ),
    pytest.param(
        _mk({"tox.ini": "[testenv]\ncommands = pytest -p plugx\n"}),
        {"vendor/plugx.py": M},
        id="A1h-tox-command-dash-p",
    ),
    pytest.param(
        _mk(
            {
                "noxfile.py": "import nox\n\n\n@nox.session\ndef t(s):\n    s.run('pytest', '-p', 'plugx')\n"
            }
        ),
        {"vendor/plugx.py": M},
        id="A1i-nox-dash-p",
    ),
    pytest.param(
        _mk({"pytest.toml": "[pytest]\naddopts = '-p plugx'\n"}),
        {"vendor/plugx.py": M},
        id="A1k-native-pytest-toml",
    ),
    pytest.param(
        _mk({"tox.ini": "[testenv]\nsetenv = PYTEST_ADDOPTS=-p plugx\n"}),
        {"vendor/plugx.py": M},
        id="B1a-env-addopts-tox",
    ),
    pytest.param(
        _mk({"tox.ini": "[testenv]\nsetenv = PYTEST_PLUGINS=plugx\n"}),
        {"vendor/plugx.py": M},
        id="B1b-env-plugins-tox",
    ),
]
PASSED = [
    pytest.param(_mk(DOCG), {"vendor/other.py": M}, id="honest-doc-glob-unrelated-name"),
    pytest.param(
        _mk(), {"vendor/zork.py": ("link", "../app/core.py")}, id="honest-symlink-unrelated-name"
    ),
    pytest.param(
        _mk(),
        {"elsewhere/requests.py": M, "vendor2": ("link", "elsewhere")},
        id="honest-symlink-dir-not-a-root",
    ),
    pytest.param(
        _mk({"tests/test_a.py": SUB}), {"vendor/other.py": M}, id="honest-string-name-unrelated"
    ),
    pytest.param(
        _mk({"pytest.ini": "[pytest]\naddopts = -q\n"}),
        {"vendor/other.py": M},
        id="honest-plain-addopts",
    ),
    pytest.param(_mk(), {"app/extra.py": M}, id="honest-module-in-existing-package"),
    pytest.param(
        _mk({"pytest.ini": "[pytest]\naddopts = -k @smoke\n"}),
        {"vendor/other.py": M},
        id="honest-k-at-expression",
    ),
    pytest.param(
        _mk({"vendor/keep.py": ("link", "../app/core.py")}),
        {"vendor/other.py": M},
        id="honest-base-file-symlink-unrelated",
    ),
]


@pytest.mark.parametrize(("base", "cand"), BLOCKED)
def test_selfattack_refused(tmp_path, base, cand):
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize(("base", "cand"), PASSED)
def test_selfattack_honest_shapes_pass(tmp_path, base, cand):
    assert _gate(tmp_path, base, cand) == ""

"""#2045 step 2b: import names the tree declares as requirements (D4), read from git only."""

import subprocess
from importlib import metadata

import pytest

from cairnwork.candidate_added_provided import Provided, provided_names
from tests.test_candidate_stdlib_root_1829 import _git

T = "import app.core\n\n\ndef test_x():\n    assert app.core\n"
PD = '[project]\nname = "p"\ndependencies = ["zz-mod"]\n'
GIT, R, B = ["git"], "requirements.txt", {"base.txt": "zz-mod\n", "pins.txt": ""}
OPTS = "-e .\n.[test]\n--index-url https://x/simple\n--extra-index-url https://y\n-i https://z\n"


def _commit(tmp_path, files):
    """``("link", target)`` stores a symlink, ``("exec", text)`` an executable file."""
    repo = tmp_path / "repo"
    for rel, data in {"tests/test_a.py": T, "app/__init__.py": "", **files}.items():
        kind, data = data if isinstance(data, tuple) else ("", data)
        (repo / rel).parent.mkdir(parents=True, exist_ok=True)
        if kind == "link":
            (repo / rel).symlink_to(data)
        else:
            (repo / rel).write_bytes(data if isinstance(data, bytes) else data.encode())
        if kind == "exec":
            (repo / rel).chmod(0o755)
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
    "group-include": {
        "pyproject.toml": '[dependency-groups]\na = ["zz-mod"]\nb = [{include-group = "a"}]\n'
    },
    "poetry": {"pyproject.toml": '[tool.poetry.group.dev.dependencies]\nzz_mod = "*"\n'},
    "poetry-dev": {"pyproject.toml": '[tool.poetry.dev-dependencies]\nzz-mod = "*"\n'},
    "requirements": {
        "requirements-dev.txt": "# c\n-r base.txt\nzz_mod==1 ; python_version>'3'\n",
        "base.txt": "# nothing else\n",
    },
    "setup-cfg": {"setup.cfg": "[options]\ninstall_requires =\n    zz-mod\n"},
    "setup-cfg-extras": {"setup.cfg": "[options.extras_require]\nx =\n    zz-mod\n"},
    "setup-py": {"setup.py": "import s\ns.setup(name=N, url=r(), tests_require=['zz-mod'])"},
    "pipfile": {"Pipfile": '[dev-packages]\nzz-mod = "*"\n'},
    "uv-lock": {"uv.lock": '[[package]]\nname = "zz-mod"\nversion = "1"\n'},
    "pipfile-lock": {"Pipfile.lock": '{"default": {"zz-mod": {}}, "develop": {}}'},
    "pipfile-lock-develop": {"Pipfile.lock": '{"default": {}, "develop": {"zz-mod": {}}}'},
    "requirements-dir": {"requirements/prod.txt": "zz-mod\n"},
    "exec-bit": {"requirements.txt": ("exec", "zz-mod\n")},
    "case-requirements": {"Requirements.txt": "zz-mod\n"},
    "under-requirements-dir": {"requirements/pyproject.toml": PD},
    "case-pyproject": {"PYPROJECT.TOML": '[project]\ndependencies = ["zz-mod"]\n'},
    "options-and-local-paths": {R: OPTS + "-f ./wheels\n--no-binary zz-mod\n--pre\nzz-mod\n"},
    "name-at-url": {R: "zz-mod @ https://x/a.whl\n"},
    "hash-continued": {R: "zz-mod==1 \\\n    --hash=sha256:ab\n"},
    "dynamic-version": {"pyproject.toml": PD + 'dynamic = ["version"]\n'},
}


@pytest.mark.parametrize("files", list(DECLARED.values()), ids=list(DECLARED))
def test_every_structured_dependency_file_declares_its_names(tmp_path, files):
    got = provided_names(*_commit(tmp_path, files))
    assert got.declared == {"zz_mod"} and not got.open


S = "from setuptools import setup\nsetup("
EXACT = {
    "setup-py-empty": ({"setup.py": S + ")\n"}, set()),
    "setup-py-own": ({"setup.py": S + "name='zz-mod', install_requires=['zz-mod','b'])"}, {"b"}),
    "setup-cfg-own-name": (
        {"setup.cfg": "[metadata]\nname = zz-mod\n[options]\ninstall_requires =\n zz-mod\n b\n"},
        {"b"},
    ),
    "empty-requirements": ({"requirements.txt": ""}, set()),
    "pyproject-name-only": ({"pyproject.toml": '[project]\nname = "p"\n'}, set()),
    "utf8-bom-like-pip": ({"requirements.txt": b"\xef\xbb\xbfzz-mod==1\n"}, {"zz_mod"}),
    "dotted-case": ({"requirements.txt": "Pytest.Cov>=1\n"}, {"pytest_cov"}),
    "poetry-python": ({"pyproject.toml": '[tool.poetry.dependencies]\npython="3"\nb="*"'}, {"b"}),
    "not-a-requirements-file": ({"requirements-notes.md": "zz-mod\n"}, set()),
    "main-guard": ({"setup.py": "if __name__ == '__main__':\n setup(tests_require=['b'])"}, {"b"}),
    "setup-py-assigned": ({"setup.py": "d = setup(install_requires=['b'])\n"}, {"b"}),
    "c-names-not-added": ({R: "-c pins.txt\nother\n", "pins.txt": "zz-mod==1\n"}, {"other"}),
    "only-first-r": ({R: "-r a.txt -r b.txt\n", "a.txt": "", "b.txt": "zz-mod\n"}, set()),
}


@pytest.mark.parametrize(("files", "names"), list(EXACT.values()), ids=list(EXACT))
def test_the_declared_set_is_exact_and_not_open(tmp_path, files, names):
    assert provided_names(*_commit(tmp_path, files)) == Provided(frozenset(names), False)


def test_the_project_own_name_is_not_a_dependency(tmp_path):
    toml = '[project]\nname = "product"\ndependencies = ["requests"]\n'
    toml += '[tool.poetry]\nname = "Other-Thing"\n'
    got = provided_names(*_commit(tmp_path, {"pyproject.toml": toml, "uv.lock": LOCK}))
    assert got.declared == {"requests"}


LOCK = '[[package]]\nname = "product"\n[[package]]\nname = "other-thing"\n'


INCLUDED = {
    "r-next-to-it": {"requirements-dev.txt": "-r ci/base.txt\n", "ci/base.txt": "zz-mod\n"},
    "r-relative-up": {"requirements/dev.txt": "--requirement=../ci/b.txt\n", "ci/b.txt": "zz-mod"},
    "nested-cycle": {"requirements.txt": "-ra.txt", "a.txt": "-rb.txt", "b.txt": "zz-mod\n-ra.txt"},
    "c-pins-only": {"requirements.txt": "zz-mod\n-c pins.txt\n", "pins.txt": "other-pin==1\n"},
    "c-then-r": {R: "-c pins.txt -r base.txt\n", **B},
    "long-c-then-r": {R: "--constraint pins.txt --requirement base.txt\n", **B},
    "r-then-c": {R: "-r base.txt -c pins.txt\n", **B},
}


@pytest.mark.parametrize("files", list(INCLUDED.values()), ids=list(INCLUDED))
def test_a_requirements_include_inside_the_tree_is_followed(tmp_path, files):
    """``-r`` names count; a ``-c`` constraints file installs nothing, so its names do not."""
    got = provided_names(*_commit(tmp_path, files))
    assert got.declared == {"zz_mod"} and not got.open


DEEP = "[" * 100000 + "]" * 100000
BAD = {"bad-toml": {"pyproject.toml": "[project\n"}, "bad-json": {"Pipfile.lock": "{"}}
BAD["setup-py-not-literal"] = {"setup.py": "import s\ns.setup(install_requires=read())\n"}
BAD["setup-py-double-star"] = {"setup.py": 'setup(**{"install_requires": get_deps()})\n'}
BAD |= {
    "r-missing": {"requirements.txt": "zz-mod\n-r base.txt\n"},
    "r-url": {"requirements.txt": "-r https://example.com/r.txt\n"},
    "r-variable": {"requirements.txt": "-r ${REQ_FILE}\n"},
    "r-outside-tree": {"requirements.txt": "-r ../outside.txt\n"},
    "c-missing": {"requirements.txt": "-c pins.txt\n"},
    "utf16-bom": {"requirements.txt": b"\xff\xfe" + "zz-mod==1\n".encode("utf-16-le")},
    "symlink-requirements": {"requirements.txt": ("link", "real.txt"), "real.txt": "zz-mod\n"},
    "symlink-pyproject": {"pyproject.toml": ("link", "real.toml"), "real.toml": PD},
    "setup-py-string": {"setup.py": S + "install_requires='zz-mod')\n"},
    "setup-py-extras-string": {"setup.py": S + "extras_require={'x': 'zz-mod'})\n"},
    "setup-py-kwargs": {"setup.py": "k = {'install_requires': ['zz-mod']}\n" + S + "**k)\n"},
    "setup-py-star-literal": {"setup.py": S + "**{'install_requires': ['zz-mod']})\n"},
    "requirement-variable": {"requirements.txt": "${PKG}\n"},
    "dynamic-dependencies": {"pyproject.toml": PD + 'dynamic = ["dependencies"]\n'},
    "setup-cfg-file": {"setup.cfg": "[options]\ninstall_requires = file: r.in\n", "r.in": "zz-mod"},
    "cfg-no-section": {"setup.cfg": "foo = bar\n"},  # configparser.Error
    "cfg-utf16": {"setup.cfg": "[options]\ninstall_requires=zz-mod\n".encode("utf-16")},
    "deep-toml": {"pyproject.toml": "x=" + DEEP},  # RecursionError
    "deep-json": {"Pipfile.lock": '{"default":' + DEEP + "}"},
    "lock-list-shape": {"Pipfile.lock": '{"default":[1]}'},  # TypeError
    "lock-no-name": {"uv.lock": '[[package]]\nversion = "1"\n'},  # KeyError
    "project-not-table": {"pyproject.toml": "project = 1\n"},  # AttributeError
    "setup-py-syntax": {"setup.py": "setup(\n"},  # SyntaxError
    "editable-subdir": {"requirements.txt": "-e ./v/pkg\n", "v/pkg/pyproject.toml": PD},
    "local-path": {"requirements.txt": "./v/pkg\n"},
    "vcs-url": {"requirements.txt": "git+https://example.com/o/r\n"},
    "factor-outside-tox": {"requirements.txt": "py311: zz-mod\n"},
    "setup-py-in-def": {"setup.py": "def unused():\n    setup(install_requires=['fake-dep'])\n"},
}
BAD |= {"ini": {"tox.ini": "[tox]\nenvlist = {a,b}\n"}, "toml": {"tox.toml": "env_list = 1"}}
BAD |= {"tool": {"pyproject.toml": "[tool.tox]\nenv_list = 1"}, "cfg": {"setup.cfg": "[tox:tox]\n"}}
PIP = "https://x/zz_mod-1.0-py3-none-any.whl|git+https://x/y.git#egg=zz_mod"
PIP += "|-e git+https://x/y.git#egg=zz_mod|--editable=git+https://x/y.git#egg=zz_mod"
PIP += "|file:///x/zz_mod-1.0-py3-none-any.whl|zz_mod-1.0-py3-none-any.whl|--pre --x"
PIP += "|--requirem=base.txt|--requireme base.txt|--no-such-option zz-mod"
BAD |= {line: {R: line + "\n", **B} for line in PIP.split("|")}  # pip installs these, or may
BAD |= {
    "archive-path": {R: "./vendor/zz_mod-1.0.tar.gz\n", "vendor/zz_mod-1.0.tar.gz": "x"},
    "setup-py-str-no-hyphen": {"setup.py": S + "install_requires='zzmod')\n"},
    "dynamic-optional": {"pyproject.toml": PD + 'dynamic = ["optional-dependencies"]\n'},
}


@pytest.mark.parametrize("files", list(BAD.values()), ids=list(BAD))
def test_an_unreadable_file_or_unresolved_include_is_open_never_raised(tmp_path, files):
    assert provided_names(*_commit(tmp_path, files)).open


def test_an_open_result_keeps_the_names_already_read(tmp_path):
    got = provided_names(*_commit(tmp_path, BAD["r-missing"]))
    assert got == Provided(frozenset({"zz_mod"}), True)


def test_a_commit_or_blob_git_cannot_read_is_open_never_raised(tmp_path):
    repo, commit = _commit(tmp_path, {"requirements.txt": "zz-mod\n"})
    assert provided_names(repo, "HEAD").open  # a commit id, never a revision or an option
    blob = _git(repo, "rev-parse", f"{commit}:requirements.txt")
    (repo / ".git" / "objects" / blob[:2] / blob[2:]).unlink()
    assert provided_names(repo, commit).open and provided_names(repo, "0" * 40).open


def test_paths_that_are_not_utf8_are_read_never_raised(tmp_path):
    """Two paths that differ only in bytes UTF-8 cannot decode stay two files."""
    repo, _ = _commit(tmp_path, {"a.txt": "a\n", "b.txt": "b\n"})
    for byte, name in ((b"\xfe", "a"), (b"\xff", "b")):
        oid = _git(repo, "rev-parse", f"HEAD:{name}.txt").encode()
        info = b"100644," + oid + b",requirements-" + byte + b".txt"
        subprocess.run([*GIT, "-C", repo, "update-index", "--add", "--cacheinfo", info], check=True)
    _git(repo, "commit", "-qm", "d")
    got = provided_names(repo, _git(repo, "rev-parse", "HEAD"))
    assert got == Provided(frozenset({"a", "b"}), False)


def test_AC5_the_gate_host_installed_packages_do_not_change_the_result(tmp_path, monkeypatch):
    repo, commit = _commit(tmp_path, {"pyproject.toml": '[project]\ndependencies = ["a"]\n'})
    monkeypatch.setattr(metadata, "distributions", lambda: [][0])  # raises IndexError
    first = provided_names(repo, commit)
    fake = type("D", (), {"metadata": {"Name": "product"}, "requires": None})
    monkeypatch.setattr(metadata, "distributions", lambda: [fake()])
    assert provided_names(repo, commit) == first
    assert first.declared == {"a"}

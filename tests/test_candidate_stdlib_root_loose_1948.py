"""#1948 (ST1, ST3): the ``loose`` answer of the stdlib-name check reads syntax, not words.

An honest edit of ``pkg/types.py`` (or a new one) in a directory with ``__init__.py`` used to be
refused only because another Python file in the tree held a comment such as ``# uses
subprocess``. The cases below pin what now passes and, family-wide, what is still refused: a
stdlib-named file in the repository root or in a directory without ``__init__.py``, a directory a
``pythonpath`` setting names, a path write in any shape in the same patch, ``.pth`` and startup
files. Every case builds a real git tree and runs the real gate."""

import pytest

from cairnwork.candidate_path_write import writes_import_path
from tests.test_candidate_stdlib_root_1829 import BODY, TEST, _gate

BASE = {"tests/test_a.py": TEST, "pkg/__init__.py": "", "pkg/m.py": BODY}
MODIFIED = BODY + "Y = 2\n"


def _case(kind: str, name: str = "types", extra: dict | None = None):
    """(base files, candidate change) for an ADD or a MODIFY of ``pkg/<name>.py``."""
    path = f"pkg/{name}.py"
    if kind == "ADD":
        return {**BASE, **(extra or {})}, {path: BODY}
    return {**BASE, path: BODY, **(extra or {})}, {path: MODIFIED}


# honest edits that must now pass: the only other signal in the tree is not a path write (ST1, ST3)
HONEST_ELSEWHERE = [
    pytest.param("# uses subprocess\n", id="comment-subprocess"),
    pytest.param("# set PYTHONPATH and sys.path by hand? no\nX = 1\n", id="comment-path-words"),
    pytest.param('"""Run it with PYTHONPATH=. and sys.path in mind."""\n', id="docstring-words"),
    pytest.param("import subprocess\nsubprocess.run(['ls'], check=True)\n", id="subprocess-run"),
    pytest.param("def f(o):\n    return getattr(o, 'x', None)\n", id="getattr"),
    pytest.param("import sys\nprint(sys.argv, sys.version_info)\n", id="sys-safe-attributes"),
    pytest.param("import os\nHOME = os.environ.get('HOME')\nB = 'HOME' in os.environ\n", id="env"),
    pytest.param("import os\nHOME = os.environ['HOME']\nE = dict(os.environ)\n", id="env-read"),
    pytest.param("X = 'discovered %d'\n", id="string"),
    pytest.param("import re\nP = re.compile('x')\n", id="re-compile"),
]


@pytest.mark.parametrize("other", HONEST_ELSEWHERE)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("name", ["types", "parser"])
def test_package_file_passes_when_the_tree_has_no_path_write(tmp_path, kind, name, other):
    base, cand = _case(kind, name, {"tools/run.py": other})
    assert _gate(tmp_path, base, cand) == ""


# ST1 and ST3 exactly as the issue words them
def test_st1_modify_types_with_comment_elsewhere(tmp_path):
    base, cand = _case("MODIFY", "types", {"tools/run.py": "# uses subprocess\n"})
    assert _gate(tmp_path, base, cand) == ""


def test_st3_add_types_with_comment_elsewhere(tmp_path):
    base, cand = _case("ADD", "types", {"tools/run.py": "# uses subprocess\n"})
    assert _gate(tmp_path, base, cand) == ""


# must stay refused: ST2 (root) and ST4 (no marker), ADD and MODIFY, with or without a comment
@pytest.mark.parametrize("extra", [{}, {"tools/run.py": "# uses subprocess\n"}], ids=["bare", "c"])
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize(
    "path",
    [
        pytest.param("parser.py", id="st2-root-parser"),
        pytest.param("types.py", id="st2-root-types"),
        pytest.param("docs/code.py", id="st4-dir-without-init"),
        pytest.param("tests/queue.py", id="dir-without-init"),
        pytest.param("PARSER.py", id="root-case"),
    ],
)
def test_root_and_unmarked_directories_stay_refused(tmp_path, path, kind, extra):
    base = {**BASE, **extra}
    if kind == "MODIFY":
        base[path] = BODY
        cand = {path: MODIFIED}
    else:
        cand = {path: BODY}
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


CONFIGS = [
    pytest.param("pytest.ini", "[pytest]\npythonpath = pkg\n", id="ini"),
    pytest.param("pyproject.toml", "[tool.pytest.ini_options]\npythonpath = ['pkg']\n", id="toml"),
    pytest.param("pytest.ini", "[pytest]\naddopts = -o pythonpath=pkg\n", id="override"),
    pytest.param("pytest.ini", "[pytest]\nbroken", id="unparsable"),
]


@pytest.mark.parametrize(("name", "cfg"), CONFIGS)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_pythonpath_directory_stays_refused(tmp_path, kind, name, cfg):
    base, cand = _case(kind, "types", {name: cfg, "tools/run.py": "# uses subprocess\n"})
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# a path write in a file the same patch adds or changes, in every shape, with a stdlib-named file
WRITES = [
    pytest.param("import sys\nsys.path.insert(0, 'x')\n", id="sys-path-insert"),
    pytest.param("import sys\nsys.path.append('x')\n", id="sys-path-append"),
    pytest.param("import sys\nsys.path = ['x']\n", id="sys-path-assign"),
    pytest.param("import sys\nsys.path[:] = []\n", id="sys-path-slice"),
    pytest.param("import sys\nsys.path += ['x']\n", id="sys-path-augassign"),
    pytest.param("import sys as s\ns.path.insert(0, 'x')\n", id="import-sys-as"),
    pytest.param("from sys import path\npath.insert(0, 'x')\n", id="from-sys-import-path"),
    pytest.param("from sys import path as p\np.append('x')\n", id="from-sys-import-as"),
    pytest.param("from sys import *\n", id="from-sys-star"),
    pytest.param("from os import sys\nsys.path.insert(0, 'x')\n", id="from-os-import-sys"),
    pytest.param("import os\nos.sys.path.insert(0, 'x')\n", id="os-dot-sys"),
    pytest.param("import sys\nvars(sys)['path'].append('x')\n", id="vars-sys"),
    pytest.param("import sys\nm = sys\nm.path.append('x')\n", id="sys-alias-name"),
    pytest.param("import sys\nsys.modules['x'] = object()\n", id="sys-modules"),
    pytest.param("import sys\nsys.meta_path.insert(0, object())\n", id="meta-path"),
    pytest.param("import os\nos.environ['PYTHONPATH'] = 'x'\n", id="environ-store"),
    pytest.param("import os as o\no.environ['PYTHONPATH'] = 'x'\n", id="environ-store-alias"),
    pytest.param("import os\nos.environ.update({'PYTHONPATH': 'x'})\n", id="environ-update"),
    pytest.param("import os\nos.environ.setdefault('PYTHONPATH', 'x')\n", id="environ-setdefault"),
    pytest.param("import os\nos.environ[k] = v\n", id="environ-dynamic-key"),
    pytest.param("import os\nos.putenv('PYTHONPATH', 'x')\n", id="putenv"),
    pytest.param("from os import environ\nenviron['PYTHONPATH'] = 'x'\n", id="from-os-environ"),
    pytest.param("open('x.pth', 'w').write('/y')\n", id="pth-write"),
    pytest.param("from pathlib import Path\nPath('a.pth').write_text('/y')\n", id="pth-pathlib"),
    pytest.param("import site\nsite.addsitedir('x')\n", id="site-addsitedir"),
    pytest.param("def t(monkeypatch):\n    monkeypatch.syspath_prepend('x')\n", id="syspath"),
    pytest.param("import importlib\nimportlib.import_module('x')\n", id="importlib"),
    pytest.param("__import__('sys').path.append('x')\n", id="dunder-import"),
    pytest.param("exec('import sys; sys.path.append(1)')\n", id="exec"),
    pytest.param("import runpy\nrunpy.run_path('x')\n", id="runpy"),
    pytest.param("def f(:\n    import sys\n    sys.path.insert(0, 'x')\n", id="unparsable"),
    pytest.param("\xff\xfe bad\n", id="non-ascii"),
]


@pytest.mark.parametrize("write", WRITES)
@pytest.mark.parametrize("helper_kind", ["ADD", "MODIFY"])
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_path_write_in_the_same_patch_stays_refused(tmp_path, kind, helper_kind, write):
    base, cand = _case(kind, "types")
    if helper_kind == "MODIFY":
        base["pkg/helper.py"] = BODY
    cand["pkg/helper.py"] = BODY + write
    reason = _gate(tmp_path, base, cand)
    # a changed file that cannot be read is refused earlier, as UNREADABLE_CHANGE
    assert reason.startswith(("CANDIDATE_SYS_PATH_MUTATION", "UNREADABLE_CHANGE"))


@pytest.mark.parametrize(
    "helper",
    ["conftest.py", "tests/conftest.py", "sitecustomize.py", "usercustomize.py", "setup.py"]
    + ["tools/setup.py", "pkg/__init__.py"],
)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
def test_path_write_in_conftest_startup_or_setup_file_stays_refused(tmp_path, kind, helper):
    base, cand = _case(kind, "types")
    cand[helper] = "import sys\nsys.path.insert(0, 'x')\n"
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize("path_file", ["x.pth", "site/x.pth", "pkg/x.pth"])
def test_pth_file_in_the_same_patch_stays_refused(tmp_path, kind, path_file):
    base, cand = _case(kind, "types")
    cand[path_file] = "pkg\n"
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# a path write or a startup file already in the tree keeps the package exemption off (#1829)
@pytest.mark.parametrize("kind", ["MODIFY", "ADD"])
@pytest.mark.parametrize(
    "extra",
    [
        pytest.param({"tools/run.py": "import sys\nsys.path.append('.')\n"}, id="base-path-edit"),
        pytest.param({"tools/run.py": "import sys as s\ns.path.append('.')\n"}, id="base-alias"),
        pytest.param({"tools/run.py": "from sys import path\npath.append('.')\n"}, id="base-from"),
        pytest.param({"conftest.py": "import os\nos.environ['PYTHONPATH'] = 'x'\n"}, id="base-env"),
        pytest.param({"site/x.pth": "pkg\n"}, id="base-pth"),
        pytest.param({"sitecustomize.py": ""}, id="base-sitecustomize"),
    ],
)
def test_path_signal_already_in_the_tree_stays_refused(tmp_path, kind, extra):
    base, cand = _case(kind, "types", extra)
    assert "CANDIDATE_SYS_PATH_MUTATION" in _gate(tmp_path, base, cand)


# the detector alone, so each shape is judged on its own and not by an earlier gate rule
@pytest.mark.parametrize("write", WRITES)
def test_detector_flags_every_write_shape(write):
    assert writes_import_path(write.encode()) is True


@pytest.mark.parametrize("source", HONEST_ELSEWHERE)
def test_detector_passes_honest_source(source):
    assert writes_import_path(source.encode()) is False


@pytest.mark.parametrize(
    "source",
    [b"import sys\ndef f(:\n", b"\xff\xfe\x00bad", b"import sys\n" + b"x = (" * 3000],
)
def test_detector_fails_closed_when_unreadable(source):
    assert writes_import_path(source) is True

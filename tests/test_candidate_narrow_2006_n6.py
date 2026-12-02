"""Issue #2006 family N6: permit pickle/marshal serialization without permitting loaders."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Mapping
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

IDENT = ["-c", "user.name=t", "-c", "user.email=t@t"]
HEADER = "import os\nimport stat\n\n"
SIGNAL_CLASS = "def go():\n    os.system('true')\n"
NORM = "def norm(p):\n    return p\n"
TEST_N = "from pkg.util import norm\n\ndef test_n():\n    assert norm('a') == 'a'\n"
BASE = {"pkg/util.py": HEADER + SIGNAL_CLASS + "\n" + NORM}


def _git(repo: Path, *args: str) -> str:
    out = subprocess.run(
        ["git", "-C", str(repo), *IDENT, *args], check=True, capture_output=True, text=True
    )
    return out.stdout.strip()


def _write(repo: Path, files: Mapping[str, str]) -> None:
    for name, text in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.is_symlink() or target.exists():
            target.unlink()
        target.write_text(text)


def verdict(source: str) -> str:
    repo = Path(tempfile.mkdtemp()).resolve()
    _git(repo, "init", "-q")
    _write(repo, {"pkg/__init__.py": "", **BASE})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    base_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"pkg/util.py": HEADER + source + "\n" + SIGNAL_CLASS + "\n" + NORM})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "candidate")
    candidate_sha = _git(repo, "rev-parse", "HEAD")
    _write(repo, {"tests/test_n.py": TEST_N})
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "tests")
    test_sha = _git(repo, "rev-parse", "HEAD")
    try:
        refuse_new_sys_path_mutation(repo, base_sha, candidate_sha, ["pkg/util.py"], test_sha)
    except CandidateRejected as exc:
        return f"REFUSED {exc}"
    return "ACCEPTED"


PASS = [
    "import pickle\npickle.dumps(obj)",
    'import pickle\nf = open("cache.pickle", "wb")\npickle.dump(obj, f)',
    "import marshal\nmarshal.dumps(code)",
    "import pickle\npickle.dumps(obj, protocol=pickle.HIGHEST_PROTOCOL)",
]


@pytest.mark.parametrize("source", PASS)
def test_n6_serializers_pass(source: str) -> None:
    assert verdict(source) == "ACCEPTED"


BLOCK = [
    "import pickle",
    "import marshal",
    "import pickle, os",
    "import pickle as p\np.dumps(x)",
    "import pickle\nx = pickle",
    "from pickle import dumps\nx = dumps(obj)",
    'from marshal import dump\nimport inspect\ninspect.getmodule(dump).load(open("f", "rb"))',
    "from pickle import dumps\nimport inspect\ninspect.getmodule(dumps).loads(b)",
    "import pickle\npickle.loads(b)",
    "import pickle\npickle.load(f)",
    "import pickle\npickle.Unpickler(f).load()",
    "from pickle import loads",
    "from pickle import *",
    "import pickle as p\np.loads(b)",
    "import pickle\ngetattr(pickle, 'loads')",
    "import pickle\npickle.__dict__['loads']",
    "import marshal\nmarshal.loads(b)",
    "import marshal\nexec(marshal.loads(b))",
    "import pickle\npickle.dumps(obj)\nimport sys\nsys.path.insert(0, 'x')",
    "import pickle\nx = pickle.loads",
    "import pickle\npickle.dumps(obj).__class__",
    "import pickle\npickle.dumps(__import__('m'))",
    "import pickle\npickle.dumps(exec('import sys'))",
    "import pickle\npickle.dumps(eval('1'))",
    "import pickle\nclass K:\n    X = pickle.dumps(compile('1', 'f', 'eval'))",
    "import pickle, pydoc\npickle.dumps(pydoc.locate('x'))",
    "import pickle, importlib\npickle.dumps(importlib.import_module('x'))",
    "import copyreg",
    "import shelve\nshelve.open(p)",
    "import pickle\npickle.Pickler(f).dump(o)\npickle.loads(b)",
    "import pickle\nx = pickle.dumps(obj), pickle_loads(b)",
    "import pickle\nx = pickle.dumps(obj), obj.marshal(b)",
    'import pickle\nx = (pickle.dumps(obj), "marshal")',
    "import pickle\nx = pickle.dumps(obj, protocol=2), f(pickle_x=1)",
    "import pickle\nx = pickle.dumps(obj), (lambda pickle_x: 1)",
    "import pickle\nx = pickle.dumps(obj), b'Pickle'",
]


@pytest.mark.parametrize("source", BLOCK)
def test_n6_unsafe_pickle_marshal_stays_hot(source: str) -> None:
    assert verdict(source).startswith("REFUSED")

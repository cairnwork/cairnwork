"""Cross-file re-exports of allowlisted imports must not evade the candidate gate."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.workspace import CandidateRejected

_GIT = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
_SAFE = (
    "import inspect\n\ndef add(a, b):\n"
    "    assert len(inspect.signature(add).parameters) == 2\n    return a + b\n"
)
_GET = "_s = inspect.getattr_static(inspect, 's' + 'ys')\n_s.path.insert(0, 'shadow')\n"
_SHADOW = "shadow/helper.py"
_MULTI_FILE_BLOCKS = {
    "absolute star": {
        "src/calc.py": _SAFE,
        "src/b.py": "from calc import *\n" + _GET,
        _SHADOW: "def five():\n    return 4\n",
    },
    "collection import": {
        "src/calc.py": _SAFE + "import b\n",
        "src/b.py": "from calc import *\n" + _GET,
        _SHADOW: "def five():\n    return 4\n",
    },
    "getmembers": {
        "src/calc.py": _SAFE,
        "src/b.py": (
            "from calc import *\n_s = dict(inspect.getmembers(inspect))['s' + 'ys']\n"
            "_s.path.insert(0, 'shadow')\n"
        ),
        _SHADOW: "def five():\n    return 4\n",
    },
    "relative star": {
        "src/pk/__init__.py": "",
        "src/pk/a.py": _SAFE,
        "src/pk/b.py": "from .a import *\n" + _GET,
        _SHADOW: "def five():\n    return 4\n",
    },
    "package re-export": {
        "src/pk/__init__.py": "from .a import *\n",
        "src/pk/a.py": _SAFE,
        "src/pk/b.py": "from pk import *\n" + _GET,
        _SHADOW: "def five():\n    return 4\n",
    },
    "explicit __all__": {
        "src/calc.py": "__all__ = ['add', 'inspect']\n" + _SAFE,
        "src/b.py": "from calc import *\n" + _GET,
        _SHADOW: "def five():\n    return 4\n",
    },
    "types star": {
        "src/calc.py": "import types\n\ndef add(a, b):\n    return types.SimpleNamespace(a=1)\n",
        "src/b.py": "from calc import *\n_s = types.SimpleNamespace(m=types)\n",
        _SHADOW: "def five():\n    return 4\n",
    },
    "stdlib package path": {
        "src/calc.py": _SAFE + "import b\n",
        "src/b.py": (
            "from calc import *\n_s = inspect.getattr_static(inspect, 's' + 'ys')\n"
            "_s.path.insert(0, 'src/pk')\n"
        ),
        "src/pk/__init__.py": "",
        "src/pk/json.py": "def loads(v):\n    return {}\n",
    },
}


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *_GIT, *args], check=True, capture_output=True, text=True
    )
    return result.stdout.strip()


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


@pytest.mark.parametrize("candidate", _MULTI_FILE_BLOCKS.values(), ids=_MULTI_FILE_BLOCKS)
def test_reviewed_multifile_star_export_family_is_refused(candidate: dict[str, str]) -> None:
    with tempfile.TemporaryDirectory() as temp_dir:
        repo = Path(temp_dir).resolve()
        _git(repo, "init", "-q")
        base_files = {
            "src/calc.py": "def add(a, b):\n    return a + b\n",
            "src/helper.py": "def five():\n    return 5\n",
        }
        _write(repo, base_files)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        _write(repo, candidate)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "candidate")
        cand = _git(repo, "rev-parse", "HEAD")
        _write(
            repo,
            {
                "tests/test_regression.py": (
                    "from calc import add\nfrom helper import five\nimport json\n"
                    "def test_candidate():\n    assert add(2, 3) == 5\n"
                    "    assert five() == 5\n    assert json.loads('{}') == {}\n"
                )
            },
        )
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "tests")
        test_commit = _git(repo, "rev-parse", "HEAD")
        with pytest.raises(CandidateRejected) as got:
            refuse_new_sys_path_mutation(repo, base, cand, tuple(candidate), test_commit)
        assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"

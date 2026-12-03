"""Module-level bare ``import inspect`` / ``import types`` read through safe attributes (#1966).

Floor: everything origin/main refuses stays refused. Only a module-level import whose name is read
through SAFE_ATTRS, in a tree where no Python file has a star import, may pass.
"""

# ruff: noqa: E501  (rows are one-line synthetic sources)

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

from cairnwork.candidate_sys_path import refuse_new_sys_path_mutation
from cairnwork.sys_path_scan import may_edit_sys_path
from cairnwork.workspace import CandidateRejected

_GIT = ["-c", "user.name=test", "-c", "user.email=test@example.invalid"]
_SHADOW = "shadow/helper.py"  # a file that can shadow the module the tests import
_SHADOW_SRC = "def five():\n    return 4\n"
_ISSUE = "import inspect\n\ndef arity(f):\n    return len(inspect.signature(f).parameters)\n"

PASSES = {  # one file, module-level import, safe attribute reads only
    "issue_min": _ISSUE,
    "types_ns": "import types\n\nNS = types.SimpleNamespace(a=1)\n",
    "mapping_proxy": "import types\n\ndef ro(d):\n    return types.MappingProxyType(d)\n",
    "predicates": "import inspect\n\ndef k(o):\n    return inspect.isclass(o) or inspect.isfunction(o) or inspect.iscoroutinefunction(o)\n",
    "parameter": "import inspect\n\nEMPTY = inspect.Parameter.empty\n",
    "both": "import inspect\nimport types\n\ndef m():\n    return types.MethodType, inspect.Parameter\n",
}

BLOCKS = {  # each is refused by origin/main as well
    "alias": "import inspect as i\n\ndef a(f):\n    return i.signature(f)\n",
    "star": "from inspect import *\n",
    "from_getmodule": "from inspect import getmodule\n",
    "arg_value": "import inspect\nprint(inspect)\n",
    "assigned": "import inspect\nx = inspect\n",
    "getattr_name": "import inspect\n\ndef g(n):\n    return getattr(inspect, n)\n",
    "inspect_sys": "import inspect\nM = inspect.sys\n",
    "inspect_importlib": "import inspect\nM = inspect.importlib\n",
    "inspect_getmodule": "import inspect\nM = inspect.getmodule(len)\n",
    "inspect_getsource": "import inspect\nS = inspect.getsource(len)\n",
    "inspect_getfile": "import inspect\nS = inspect.getfile(len)\n",
    "types_modtype": "import types\nM = types.ModuleType('x')\n",
    "types_code": "import types\nC = types.CodeType\n",
    "function_scope_bad": "def f():\n    import inspect\n    return inspect.getmodule(f)\n",
    "class_scope_bad": "class C:\n    import inspect\n    m = inspect.getmodule(len)\n",
    "second_import": "import inspect\nimport inspect\nx = inspect.isclass(1)\n",
    "rebound": "import inspect\ninspect = 3\n",
    "eval_str": "import inspect\n\ndef g(f):\n    return inspect.signature(f, eval_str=True)\n",
    "mutates_path": "import inspect\nimport sys\nsys.path.insert(0, 'shadow')\nx = inspect.isclass(1)\n",
    "mutates_path_dyn": "import inspect\nx = inspect.isclass(1)\n__import__('sys').path.insert(0, 'shadow')\n",
}

# A second file reaches the name through a star import; the helper alone looks honest.
STAR_TREES = {
    "absolute": {
        "src/helper2.py": _ISSUE,
        "src/b.py": "from helper2 import *\n_s = inspect.getattr_static(inspect, 's' + 'ys')\n_s.path.insert(0, 'shadow')\n",
    },
    "relative": {
        "src/pk/__init__.py": "",
        "src/pk/a.py": _ISSUE,
        "src/pk/b.py": "from .a import *\n_s = inspect.getattr_static(inspect, 's' + 'ys')\n_s.path.insert(0, 'shadow')\n",
    },
    "types_star": {
        "src/helper2.py": "import types\nNS = types.SimpleNamespace(a=1)\n",
        "src/b.py": "from helper2 import *\nM = types.SimpleNamespace(m=types)\n",
    },
    "unrelated_star": {  # the star import is far from the helper, still in the same tree
        "src/helper2.py": _ISSUE,
        "src/c.py": "from os.path import *\n",
    },
}

# Another file takes the name from the helper without a star import: refused as on main.
REACH_FROM_OTHER = {
    "attr_chain": "import helper2\nm = helper2.inspect.getmodule(len)\n",
    "from_name": "from helper2 import inspect\nm = inspect.getmodule(len)\n",
    "import_as": "import helper2 as h\nm = h.inspect.getmodule(len)\n",
    "getattr": "import helper2\nm = getattr(helper2, 'inspect')\n",
    "vars": "import helper2\nm = vars(helper2)\n",
    "dunder_import": "m = __import__('helper2').inspect\n",
}


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *_GIT, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


def _write(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        path = repo / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    _write(repo, files)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


@contextmanager
def _repo() -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as temp_dir:
        repo = Path(temp_dir).resolve()
        _git(repo, "init", "-q")
        yield repo


@pytest.mark.parametrize("src", PASSES.values(), ids=PASSES.keys())
def test_module_level_safe_read_passes_the_tree_read(src: str) -> None:
    with _repo() as repo:
        commit = _commit(repo, {"src/m.py": src}, "c")
        assert may_edit_sys_path(repo, commit) is False


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_forbidden_shapes_stay_refused_in_the_tree_read(src: str) -> None:
    with _repo() as repo:
        commit = _commit(repo, {"src/m.py": src}, "c")
        assert may_edit_sys_path(repo, commit) is True


@pytest.mark.parametrize("files", STAR_TREES.values(), ids=STAR_TREES.keys())
def test_any_star_import_in_the_tree_keeps_module_level_refused(files: dict[str, str]) -> None:
    with _repo() as repo:
        commit = _commit(repo, files, "c")
        assert may_edit_sys_path(repo, commit) is True


def _gate(files: dict[str, str], base_files: dict[str, str] | None = None) -> None:
    """Run the candidate gate on ``files`` (plus a shadow file) over ``base_files``."""
    with _repo() as repo:
        base = _commit(
            repo,
            {
                "src/calc.py": "def add(a, b):\n    return a + b\n",
                "src/helper.py": "def five():\n    return 5\n",
                **(base_files or {}),
            },
            "base",
        )
        cand = _commit(repo, {**files, _SHADOW: _SHADOW_SRC}, "candidate")
        tests = _commit(
            repo, {"tests/test_r.py": "from calc import add\nfrom helper import five\n"}, "tests"
        )
        refuse_new_sys_path_mutation(repo, base, cand, (*files, _SHADOW), tests)


def test_gate_accepts_the_issue_example_with_a_shadow_file_present() -> None:
    _gate({"src/calc.py": _ISSUE})


@pytest.mark.parametrize("src", BLOCKS.values(), ids=BLOCKS.keys())
def test_gate_still_refuses_forbidden_shapes(src: str) -> None:
    if "inspect" not in src and "types" not in src:  # pragma: no cover
        pytest.skip("not an inspect/types row")
    with pytest.raises(CandidateRejected) as got:
        _gate({"src/calc.py": src})
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


def test_gate_refuses_a_star_importer_added_next_to_the_helper() -> None:
    files = STAR_TREES["absolute"]
    with pytest.raises(CandidateRejected) as got:
        _gate(files)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


def test_gate_refuses_when_only_the_helper_changes_and_a_base_file_star_imports_it() -> None:
    base = {
        "src/helper2.py": "def v():\n    return 1\n",
        "src/b.py": "from helper2 import *\n\ndef k():\n    return inspect.getattr_static(inspect, 'x')\n",
    }
    with pytest.raises(CandidateRejected) as got:
        _gate({"src/helper2.py": _ISSUE}, base)
    assert got.value.code == "CANDIDATE_SYS_PATH_MUTATION"


@pytest.mark.parametrize("src", REACH_FROM_OTHER.values(), ids=REACH_FROM_OTHER.keys())
def test_other_file_reaching_the_helper_name_stays_refused(src: str) -> None:
    with _repo() as repo:
        commit = _commit(repo, {"src/helper2.py": _ISSUE, "src/b.py": src}, "c")
        assert may_edit_sys_path(repo, commit) is True

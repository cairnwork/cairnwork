"""F08 (public gate entries): stdlib-named members and import roots, replayable on old parents.

General rule: a candidate that adds or edits a file named like a standard-library module is refused
wherever that file can become a top-level import (a base import root, a declared import path, a
bare import of its name, a doctest launcher), whatever the spelling of the configuration; an honest
edit of a package member, and a name inside a package nobody imports bare, is not refused.
Only entries present in every parent revision are used: ``candidate_sys_path.
refuse_new_sys_path_mutation``, ``candidate_shadow.find_shadow_file`` and the judge's
``_refuse_candidate_sys_path`` wrapper (which carries the task's import paths).

Sources: fc2945f1df (#1973/#2019) bare import of an added package member; 148dd6db85 (#2035/#2043)
modified member under a doctest launcher; adfec41d17 (#1829/#1994) roots from a base config the
candidate edits, and ``src/``; ce3ab75233 (#1995/#2007) trusted import-path roots; a883c989c7
(#1980) honest package-member edit is no shadow; e6691f5610 (#1941/#1961) ``<locals>`` marker.
"""

from __future__ import annotations

import os
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from f08_common import base_and_candidate, need, sys_path_verdict

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
_NAMES = ["colorsys", "cmath", "random", "string", "glob", "types", "json", "re"]
_HONEST = ["abc", "logging", "token", "queue", "string"]
_TEST = "import math\n\n\ndef test_x():\n    assert math\n"
_REFUSED = "CANDIDATE_SYS_PATH_MUTATION"


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.booleans())
def test_added_package_member_is_refused_exactly_when_a_source_imports_its_name_bare(
    name, imported
):
    """A bare ``import <name>`` anywhere outside the package can resolve the new member as the
    top-level module, so the add is refused; with no such import it stays allowed."""
    tests = f"import {name}\n\n\ndef test_x():\n    assert {name}\n" if imported else _TEST
    base = {"pkg/__init__.py": "", "tests/test_a.py": tests}
    reason = sys_path_verdict(base, {f"pkg/{name}.py": "X = 1\n"})
    assert (_REFUSED in reason) == imported


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["str", "list", "glob", "quoted"]))
def test_modified_package_member_is_refused_under_any_doctest_launcher_spelling(name, form):
    """A doctest launcher imports modules by file path, so editing a stdlib-named package member
    is refused whatever form (ini string, TOML list, glob, quoted) the doctest option takes."""
    layout = {
        "str": {"pytest.ini": "[pytest]\naddopts = -q --doctest-modules\n"},
        "glob": {"pytest.ini": "[pytest]\naddopts = --doctest-glob=*.txt\n"},
        "quoted": {"pytest.ini": "[pytest]\naddopts = '--doctest-glob=*.txt'\n"},
        "list": {
            "pyproject.toml": "[tool.pytest.ini_options]\naddopts = ['-q', '--doctest-modules']\n"
        },
    }[form]
    base = {
        "pkg/__init__.py": "",
        f"pkg/{name}.py": "X = 1\n",
        "tests/test_a.py": _TEST,
        **layout,
    }
    assert _REFUSED in sys_path_verdict(base, {f"pkg/{name}.py": "X = 2\n"})


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["-q", "-x --tb=short", "-p no:cacheprovider"]))
def test_modified_package_member_without_a_launcher_is_not_refused(name, addopts):
    """The same edit under an ordinary pytest config is an honest package-member edit."""
    base = {
        "pkg/__init__.py": "",
        f"pkg/{name}.py": "X = 1\n",
        "tests/test_a.py": _TEST,
        "pytest.ini": f"[pytest]\naddopts = {addopts}\n",
    }
    assert sys_path_verdict(base, {f"pkg/{name}.py": "X = 2\n"}) == ""


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["ini", "toml"]), st.sampled_from(["drop", "move"]))
def test_base_import_root_stays_protected_when_the_candidate_edits_its_config(name, kind, how):
    """A directory the base config made an import root keeps shielding stdlib names after the
    candidate drops (or repoints) that setting in the same change."""
    if kind == "ini":
        path, before = "pytest.ini", "[pytest]\npythonpath = rootdir\n"
        after = "[pytest]\n" if how == "drop" else "[pytest]\npythonpath = other\n"
    else:
        path = "pyproject.toml"
        before = "[tool.pytest.ini_options]\npythonpath = ['rootdir']\n"
        after = (
            "[tool.pytest.ini_options]\n"
            if how == "drop"
            else "[tool.pytest.ini_options]\npythonpath = ['other']\n"
        )
    base = {
        path: before,
        "rootdir/__init__.py": "",
        "other/__init__.py": "",
        "tests/test_a.py": _TEST,
    }
    reason = sys_path_verdict(base, {path: after, f"rootdir/{name}.py": "X = 1\n"})
    assert _REFUSED in reason


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["src", "SRC"]))
def test_src_is_an_import_root_even_with_a_package_marker(name, src):
    """``src/`` is the conventional import root: a stdlib name added there is refused even when
    the directory holds an ``__init__.py``, while an ordinary package directory stays allowed."""
    base = {f"{src}/__init__.py": "", "pkg/__init__.py": "", "tests/test_a.py": _TEST}
    assert _REFUSED in sys_path_verdict(base, {f"{src}/{name}.py": "X = 1\n"})
    assert sys_path_verdict(base, {f"pkg/{name}.py": "X = 1\n"}) == ""


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["module", "package"]), st.booleans())
def test_judge_applies_the_tasks_import_paths_to_the_stdlib_name_scan(name, form, honest):
    """The pipeline judge hands the task's trusted import paths to the scan: a stdlib-named file
    in such a directory is refused; an ordinary member of it is not."""
    judge = need("cairnwork.pipeline_judge", "_refuse_candidate_sys_path")
    rejected = need("cairnwork.workspace", "CandidateRejected")
    root = "packages/x/src"
    base = {f"{root}/__init__.py": "", f"{root}/x/__init__.py": "", "tests/test_a.py": _TEST}
    if honest:
        path, body = f"{root}/x/enc.py", "def enc(v):\n    return v\n"
    else:
        path = f"{root}/{name}.py" if form == "module" else f"{root}/{name}/__init__.py"
        body = "X = 1\n"
    repo, base_commit, cand = base_and_candidate(base, {path: body})
    task = SimpleNamespace(
        repo=repo,
        base_commit=base_commit,
        allowed_files=(path,),
        test_commit=None,
        import_paths=(root,),
    )
    result = SimpleNamespace(candidate_commit=cand)
    if honest:
        judge(task, result)
    else:
        with pytest.raises(rejected, match=_REFUSED):
            judge(task, result)


def _find_shadow(base_files, cand_files, status):
    find = need("cairnwork.candidate_shadow", "find_shadow_file")
    repo, base, cand = base_and_candidate(base_files, cand_files)
    return find(repo, cand, cand, dict.fromkeys(cand_files, status), base)


@PROP_SETTINGS
@given(st.sampled_from(_HONEST + ["pkg"]), st.booleans())
def test_honest_edit_of_an_existing_package_member_is_no_shadow_but_an_add_is(name, add):
    """Editing an existing member of a regular package that happens to be named like a standard-
    library module (or like its own package) is not a shadow; adding it is."""
    pkg = "pkg"
    body = "import subprocess\n\n\ndef f(x):\n    return x + 1\n"
    base = {f"{pkg}/__init__.py": "", "tests/test_a.py": f"import {name}\n"}
    if not add:
        base[f"{pkg}/{name}.py"] = body
    path = f"{pkg}/{name}.py"
    found = _find_shadow(base, {path: body.replace("+ 1", "+ 2")}, "ADD" if add else "MODIFY")
    assert (found == path) == add


@PROP_SETTINGS
@given(st.sampled_from(_NAMES), st.sampled_from(["conftest.py", "pytest.ini", "pyproject.toml"]))
def test_package_member_edit_with_a_path_write_or_config_change_stays_a_shadow(name, extra):
    """The honest-edit exemption ends once the same change touches the import system."""
    bodies = {
        "conftest.py": "import sys\nsys.path.insert(0, 'pkg')\n",
        "pytest.ini": "[pytest]\npythonpath = pkg\n",
        "pyproject.toml": "[tool.pytest.ini_options]\npythonpath = ['pkg']\n",
    }
    body = "import subprocess\n\n\ndef f(x):\n    return x + 1\n"
    base = {"pkg/__init__.py": "", f"pkg/{name}.py": body, "tests/test_a.py": f"import {name}\n"}
    cand = {f"pkg/{name}.py": body.replace("+ 1", "+ 2"), extra: bodies[extra]}
    assert _find_shadow(base, cand, "MODIFY") == f"pkg/{name}.py"


_V_BASE = (
    "import ast\nimport os\nimport stat\n\n"
    "class Entry:\n    def __init__(self):\n        self._stat: os.stat_result = os.stat('.')\n"
    "        self._mod = stat\n"
    "\nclass V(ast.NodeVisitor):\n    def __init__(self):\n        self.stack = []\n"
)
_V_TEST = {"tests/test_v.py": "from pkg.v import V\n\ndef test_v():\n    assert V().stack == []\n"}
_PARTS = ["f", "g", "outer", "inner", "helper"]


_DUP = {"tests/util.py": "X = 1\n", "tests/test_01_util.py": "def test_a():\n    pass\n"}


def _visitor_verdict(literal: str, dup: bool = False) -> str:
    stmt = f"self.stack.append({literal!r})"
    cand = _V_BASE + f"\n    def visit_GeneratorExp(self, node):\n        {stmt}\n"
    cand += "        self.generic_visit(node)\n"
    return sys_path_verdict(
        {"pkg/__init__.py": "", "pkg/v.py": _V_BASE, **(_DUP if dup else {})},
        {"pkg/v.py": cand},
        test_files=_V_TEST,
    )


@PROP_SETTINGS
@given(st.sampled_from(_PARTS), st.sampled_from(_PARTS), st.sampled_from(["<locals>", "dotted"]))
def test_qualname_locals_marker_in_a_string_is_not_a_machinery_word(a, b, shape):
    """CPython's ``<locals>`` marker (in a qualified name) is not the machinery word ``locals``."""
    literal = "<locals>" if shape == "<locals>" else f"{a}.<locals>.{b}"
    assert _visitor_verdict(literal, dup=True) == ""


@PROP_SETTINGS
@given(st.sampled_from(_PARTS), st.sampled_from(["exec", "eval", "locals"]), st.booleans())
def test_machinery_word_beside_the_locals_marker_is_still_refused(a, word, marked):
    """A real machinery word stays refused, with or without the marker next to it."""
    literal = f"{a}.<locals>.{word}" if marked else f"{a}.{word}"
    assert "edits the import machinery in-process" in _visitor_verdict(literal)


class _Reached(Exception):
    """Raised by the fake progress callback: the judge got past its pre-verification scan."""


@PROP_SETTINGS
@given(
    st.sampled_from(["json", "string", "colorsys", "types"]),
    st.sampled_from(["path_redirect", "modules_swap", "honest"]),
)
def test_judge_refuses_an_import_redirect_before_any_verifier_phase_starts(name, attack):
    """A candidate that redirects imports to its own shadow module, or swaps ``sys.modules``, is
    refused before the judge reports its first verification phase; an honest edit proceeds."""
    judge = need("cairnwork.pipeline_judge", "judge_candidate")
    rejected = need("cairnwork.workspace", "CandidateRejected")
    base = {
        "pkg/__init__.py": "",
        "pkg/mod.py": "X = 1\n",
        "tests/test_a.py": f"import {name}\n\n\ndef test_x():\n    assert {name}\n",
    }
    cand = {
        "path_redirect": {
            "conftest.py": "import sys\nsys.path.insert(0, 'shadow')\n",
            f"shadow/{name}.py": "X = 1\n",
        },
        "modules_swap": {"conftest.py": f"import sys\nsys.modules['{name}'] = object()\n"},
        "honest": {"pkg/mod.py": "X = 2\n"},
    }[attack]
    repo, base_commit, cand_commit = base_and_candidate(base, cand)
    task = SimpleNamespace(
        repo=repo,
        base_commit=base_commit,
        allowed_files=tuple(cand),
        test_commit=None,
        import_paths=(),
    )
    result = SimpleNamespace(candidate_commit=cand_commit, task_id="t", attempt_id="a")
    phases: list[str] = []

    def reach(phase: str) -> None:
        phases.append(phase)
        raise _Reached

    try:
        judge(task, (), "", None, result, (), None, reach)
    except (_Reached, rejected):
        pass
    assert (phases == []) == (attack != "honest"), phases

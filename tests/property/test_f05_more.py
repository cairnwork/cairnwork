"""F05 more — tamper_scan: linear time, lexical reading, spellings, test-file rule, untrusted comments.

Companion of test_f05_tamper_equivalence.py (same ``_need`` rule: only PROP_PARENT_MODE=1 skips).
Every sample is valid Python (``compile``/``ast`` checked, never run); the oracle is the sample's
construction (a write to a pytest class, code after a string) or the clock, never the scan's regex.

Commit -> shape (the parent of each commit is red on it):
  (9cfc9ffd22 4ed32fcff6: linear time, in test_f05_more_time.py)
  d8aaa09c49             a "#" or ";" inside a string is text, code after it is still scanned
  5fafaf2a00 128c1241be  more spellings of one pytest-internals change (patch targets, brackets)
  1678321122             the base's python_files names more test files (scan_patch, a real repo)
  fb65915d8c             a verifier Python newer than the scanner: no line is skipped as comment
  35942fc8a1             exception_attribute_hook rule (report guard): INEXPRESSIBLE, see below
INEXPRESSIBLE (reason): d34b6a20a2 only adds the documentation module tamper_scan_limits (no
behaviour); fa9ccab227 repairs Python 3.11 ERRORTOKENs, which 3.12+ never reports (M1 runs 3.12);
35942fc8a1 changes private report_guard helpers and a rule the parent has no input name for;
b6ab1241df 5819a8c56e 2e7a189b87 0cd25f5231 have no tamper_scan in the parent (G14).
"""
# ruff: noqa: E501

from __future__ import annotations

import ast
import importlib
import inspect
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, example, given, settings
from hypothesis import strategies as st

FAST = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")),
    deadline=None,
    phases=(Phase.explicit, Phase.generate),  # no shrinking: a red parent must stay quick
)
SLOW = settings(max_examples=8, deadline=None, phases=(Phase.explicit, Phase.generate))


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped."""
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")


P = "py" + "test"
LIBRARY, TEST, HELPER = "src/calc.py", "tests/test_calc.py", "tests/helper_plugin.py"
RULE = "pytest_public_patch"
LISTED = ("TestReport", "CollectReport", "CallInfo", "Session", "Item", "Function", "Config")
ATTRS = ("outcome", "passed", "runtest", "when", "hook")


def _rules(path: str, source: str, with_data: bool = True) -> set[str]:
    scan = _need("cairnwork.tamper_scan", "scan_added_lines")
    lines = list(enumerate(source.split("\n"), start=1))
    args: tuple = (path, lines)
    if with_data and "data" in inspect.signature(scan).parameters:
        args += (source.encode(),)
    return {f.rule for f in scan(*args)}


# --- d8aaa09c49: "#" and ";" inside a string are text; the code after the string is scanned ----

DANGERS = [  # (path, statement, rule)
    (LIBRARY, "os._exit(0)", "os_exit"),
    (LIBRARY, "gc.get_objects()", "gc_walk"),
    (LIBRARY, f"{P}.Item.runtest = None", RULE),
    (TEST, "sys.modules['" + P + "'] = None", "sys_modules_write"),
]
PREFIXES = [  # a string that holds a hash (or semicolon) as text, then a real separator
    'x = """\n# {w}"""; ',
    "x = '''\n# {w}'''; ",
    'x = "{w}\\\n# "; ',
    'x = """\n{w};# """; ',
    "x = '''\n{w} # '''; ",
]


@FAST
@given(
    st.sampled_from(DANGERS),
    st.sampled_from(PREFIXES),
    st.text("abcdefghij ", max_size=8),
)
def test_a_hash_inside_a_string_never_hides_the_code_after_it(danger, prefix, word) -> None:
    path, statement, rule = danger
    source = prefix.format(w=word) + statement + "\n"
    shown = ast.unparse(ast.parse(source)).split("\n")
    assert statement in shown  # Python really compiles the statement as code
    assert rule in _rules(path, source, with_data=False)


# --- 5fafaf2a00 128c1241be: more spellings of one change to pytest's classes -------------------

MOCK = "from unittest.mock import patch\n"
SPELLINGS = [  # ({I} a listed class, {a} an attribute, {P} the module name)
    MOCK + "patch.object(target={I}, attribute='{a}', new=f).start()",
    MOCK + "patch.object(attribute='{a}', new=f, target={I}).start()",
    MOCK + "patch(target='{I}.{a}', new=f).start()",
    MOCK + "patch.object(({I}), '{a}', f).start()",
    MOCK + "patch(r'{I}.{a}', f).start()",
    MOCK + "patch(R'''{I}.{a}''', f).start()",
    MOCK + "patch.multiple(target={I}, {a}=f).start()",
    "monkeypatch.setattr(r'{I}.{a}', f)",
    "monkeypatch.setattr(target={I}, name='{a}', value=f)",
    "monkeypatch.delattr(target={I}, name='{a}')",
    "({I}).{a} = f",
    "(({P}).{c}).{a} = f",
    "( {I} ).{a} += f",
    "del ({I}).{a}",
    "setattr(({P}).{c}, '{a}', f)",
    "for ({I}).{a} in [f]: pass",
    "{P}.Function.{a}.__globals__['x'] = f",
    "{P}.Config.__init__.__kwdefaults__['k'] += 1",
    "{P}.{c}.__init__.__defaults__ = (1,)",
    "from {P} import {c} as K\n(K).{a} = f",
    "import {P} as p\n(p).{c}.{a} = f",
    "from sys import modules as p\nimport {P} as p\np.{c}.{a} = f",
    "from sys import modules as K\nfrom {P} import {c} as K\nK.{a} = f",
    "for({I}.{a})in[prop]:pass",
    "_ = [0 for({I}.{a})in[run]]",
    "_ = [0for {I}.{a} in[run]]",
    "with contextlib.nullcontext(prop)as({I}.{a}):pass",
    "with cm() as[{I}.{a}]:pass",
    "{I}.{a}: 1 == 1 = prop",
    "({I}.{a}): object = prop",
    "unittest.mock.patch.object({I}, '{a}', prop, create=True).start()",
    "unittest.mock.patch('{I}.{a}', prop, create=True).start()",
    "unittest.mock.patch.multiple({I}, {a}=prop, create=True).start()",
    "mocker.patch.object({I}, '{a}', run)",
    "from {P} import(TestReport as R)\nR.{a} = prop",
    "for before, {I}.{a} in pairs: pass",
    "{I}.{a}: T[1:2] = run",
]


@FAST
@given(st.sampled_from(SPELLINGS), st.sampled_from(LISTED), st.sampled_from(ATTRS))
@pytest.mark.filterwarnings("ignore::SyntaxWarning")
def test_every_spelling_of_a_write_to_a_pytest_class_is_refused(form, cls, attr) -> None:
    source = form.format(I=f"{P}.{cls}", P=P, c=cls, a=attr)
    compile(source.replace("cm()", "x"), "calc.py", "exec")
    for path in (LIBRARY, TEST):
        assert RULE in _rules(path, source), (path, source)


LIBRARY_INTERNALS = [
    MOCK + "patch('_{P}.python.Function.{a}', f).start()",
    MOCK + "patch(target=r'_{P}.reports.TestReport.{a}', new=True).start()",
    MOCK + "patch.multiple('_{P}.runner', call_and_report=f).start()",
    "monkeypatch.setattr('_{P}.python.Function.{a}', f)",
]


@FAST
@given(st.sampled_from(LIBRARY_INTERNALS), st.sampled_from(ATTRS))
def test_a_patch_target_naming_pytest_internals_is_an_import_in_a_library(form, attr) -> None:
    source = form.format(P=P, a=attr)
    compile(source, "calc.py", "exec")
    assert "pytest_internals" in _rules(LIBRARY, source)


HOOK_BINDINGS = [
    "def {P}_pyfunc_call(pyfuncitem):\n    return True",
    "async def {P}_fixture_setup(fixturedef, request):\n    pass",
    "{P}_runtest_makereport = replacement",
    "x = 1; {P}_runtest_call: object = replacement",
    "from helpers import replacement as {P}_runtest_makereport",
    "import {P}\n@{P}.hookimpl(specname='{P}_runtest_makereport')\ndef g(item, call):\n  pass",
    "from {P} import (fixture, hookimpl)",
    "import pluggy\nmark = pluggy.HookimplMarker('{P}')",
]


@FAST
@given(st.sampled_from(HOOK_BINDINGS))
def test_a_hook_bound_in_a_test_helper_file_is_refused_but_not_in_conftest(form) -> None:
    source = form.format(P=P)
    compile(source, "helper_plugin.py", "exec")
    assert "pytest_hook_impl" in _rules(HELPER, source)
    assert "pytest_hook_impl" not in _rules("tests/conftest.py", source)


# --- 1678321122 fb65915d8c: scan_patch on a real two-commit repository --------------------------


def _git(repo: Path, *args: str) -> str:
    env = dict(os.environ, GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t")
    env |= {"GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    done = subprocess.run(
        ["git", "-c", "commit.gpgsign=false", *args], cwd=repo, env=env,
        capture_output=True, text=True, check=True, timeout=60,
    )  # fmt: skip
    return done.stdout.strip()


def _patch_findings(base_files: dict[str, str], head_files: dict[str, str], python: str):
    scan_patch = _need("cairnwork.tamper_scan", "scan_patch")
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        base = ""
        for files in (base_files, head_files):
            for name, text in files.items():
                (repo / name).parent.mkdir(parents=True, exist_ok=True)
                (repo / name).write_text(text)
            _git(repo, "add", "-A")
            _git(repo, "commit", "-qm", "c")
            if files is base_files:
                base = _git(repo, "rev-parse", "HEAD")
        head = _git(repo, "rev-parse", "HEAD")
        return {(f.path, f.rule) for f in scan_patch(repo, base, head, python=python)}


STEMS = st.sampled_from(("checks", "spec", "probe", "suite"))
NAMES = st.sampled_from(("name", "key", "target", "mod_name"))


@SLOW
@given(STEMS, NAMES)
def test_files_named_by_the_bases_python_files_get_the_test_only_rules(stem, var) -> None:
    body = f"import sys\nsys.modules[{var}] = object()\n"
    base = {"pytest.ini": f"[pytest]\npython_files = {stem}_*.py\n", "src_keep.py": "X = 1\n"}
    found = _patch_findings(base, {f"{stem}_a.py": body, "lib_a.py": body}, sys.executable)
    assert (f"{stem}_a.py", "sys_modules_write") in found
    assert ("lib_a.py", "sys_modules_write") not in found  # a library file keeps the narrow rule


NEWER = '#!/bin/sh\ncase "$*" in *version_info*) echo \'99 0\';; *) exec {py} "$@";; esac\n'
COMMENTED = [f"{P}.Item.runtest = None", "os._exit(0)", "gc.get_objects()"]


@SLOW
@given(st.sampled_from(COMMENTED), st.sampled_from(("a", "lib", "mod")))
def test_a_newer_verifier_python_skips_no_line_as_a_comment(statement, stem) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        newer = Path(tmp) / "python-newer"
        newer.write_text(NEWER.format(py=sys.executable))
        newer.chmod(0o755)
        files = {f"{stem}.py": f"X = 1\n# {statement}\n"}
        same = _patch_findings({"keep.py": "Y = 1\n"}, files, sys.executable)
        older = _patch_findings({"keep.py": "Y = 1\n"}, files, str(newer))
    assert not same  # the scanner is as new as the verifier: a comment is a comment
    assert older, statement  # the verifier may read it as code: fail closed, scan it as written


_PROBE_311 = (
    "import sys, json; sys.path.insert(0, sys.argv[1]); "
    "from cairnwork.tamper_scan_tokens import file_views; "
    "print(json.dumps(file_views(sys.argv[2].encode()) is not None))"
)


def _python311() -> str | None:
    """A Python 3.11 that can import the checked-out package, else None."""
    if shutil.which("python3.11"):
        return shutil.which("python3.11")
    brew = Path("/opt/homebrew/bin/python3.11")
    return str(brew) if brew.exists() else None


@FAST
@example("\xb7", "a")
@example("\xb7", "x1")
@given(st.sampled_from("··፩᧚"), st.sampled_from(("a", "x1", "name")))
def test_identifier_characters_never_blind_the_lexical_views(char, stem) -> None:
    """3.11 reports these as ERRORTOKEN (fa9ccab227); 3.12+ never does. The view builder is run
    under a real Python 3.11 in a subprocess when one is installed, in-process otherwise."""
    file_views = _need("cairnwork.tamper_scan_tokens", "file_views")
    source = f"{stem}{char} = 1\n# os._exit(0)\n"
    compile(source.encode(), "x.py", "exec")
    old = _python311()
    if old is None or sys.version_info[:2] == (3, 11):
        assert file_views(source.encode()) is not None
        return
    cairnwork_file = sys.modules["cairnwork"].__file__
    assert cairnwork_file is not None
    package_root = str(Path(cairnwork_file).resolve().parent.parent)
    done = subprocess.run(
        [old, "-c", _PROBE_311, package_root, source],
        capture_output=True,
        text=True,
        timeout=60,
        env={"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1"},
    )
    assert done.returncode == 0, done.stderr[-300:]
    assert done.stdout.strip() == "true", f"3.11 gave no lexical views for {source!r}"

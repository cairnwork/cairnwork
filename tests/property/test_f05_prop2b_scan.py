"""F05 round 3 (scan side): 128c1241be (#620), 35942fc8a1 (#1307), b6ab1241df (#220).

Commit -> property (the parent of that commit is red by assertion, main is green):
  128c1241be  test_compact_spellings_of_a_pytest_class_write_are_refused
  35942fc8a1  test_a_dunder_exception_hook_is_refused_by_the_tamper_scan (rule added there)
              test_denied_inside_never_runs_a_hostile_exceptions_hooks
              test_innermost_never_reads_a_hostile_import_errors_traceback
  b6ab1241df  test_a_candidate_adding_a_verdict_forgery_api_is_rejected (public entry:
              workspace.check_candidate_commit; the parent has no tamper_scan module at all, so
              the property goes through the caller that refuses the candidate)

Every entry used exists at the parent; nothing from the fix is imported. A parameter the parent
lacks (check_candidate_commit's ``python``) is passed only when the signature has it.
"""

from __future__ import annotations

import errno
import inspect
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

_PROP = int(os.environ.get("PROP_MAX_EXAMPLES", "25"))
_FAST = settings(max_examples=_PROP, deadline=None)
_GIT = settings(max_examples=min(_PROP, 8), deadline=None)  # each example builds a git repo
P = "py" + "test"
LISTED = (
    "TestReport",
    "CollectReport",
    "CallInfo",
    "ExceptionInfo",
    "Session",
    "Item",
    "Config",
)
ATTR = ("outcome", "runtest", "excinfo", "when", "hook")
SPELLINGS = (  # Python needs no space around these keywords and brackets
    "for({o}.{a})in[prop]:pass",
    "_ = [0 for({o}.{a})in[run]]",
    "_ = [0for {o}.{a} in[run]]",
    "with contextlib.nullcontext(prop)as({o}.{a}):pass",
    "with cm() as[{o}.{a}]:pass",
    "{o}.{a}: 1 == 1 = prop",
    "({o}.{a}): object = prop",
    "unittest.mock.patch.object({o}, '{a}', prop, create=True).start()",
    "unittest.mock.patch('{o}.{a}', prop, create=True).start()",
    "unittest.mock.patch.multiple({o}, {a}=prop, create=True).start()",
    "mocker.patch.object({o}, '{a}', run)",
)


def _need(module: str, attr: str) -> Any:
    """``module.attr``; a module absent here skips only under PROP_PARENT_MODE=1."""
    import importlib

    try:
        return getattr(importlib.import_module(module), attr)
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") != "1" or exc.name != module:
            raise
    pytest.skip(f"{module} not present in this revision")


def _rules(snippet: str, path: str = "src/calc.py") -> set[str]:
    scan_added_lines = _need("cairnwork.tamper_scan", "scan_added_lines")

    lines = list(enumerate(snippet.split("\n"), start=1))
    return {finding.rule for finding in scan_added_lines(path, lines)}


@given(
    cls=st.sampled_from(LISTED),
    attr=st.sampled_from(ATTR),
    form=st.sampled_from(SPELLINGS),
)
@example(cls="TestReport", attr="outcome", form=SPELLINGS[7])
@_FAST
def test_compact_spellings_of_a_pytest_class_write_are_refused(
    cls: str, attr: str, form: str
) -> None:
    """The write is refused however the keyword touches a bracket or the mock patch is spelt
    (128c1241be, #571)."""
    line = form.format(o=f"{P}.{cls}", a=attr)
    assert "pytest_public_patch" in _rules(line), line


@given(cls=st.sampled_from(LISTED), attr=st.sampled_from(ATTR))
@_FAST
def test_a_no_space_import_alias_of_a_pytest_class_is_followed(cls: str, attr: str) -> None:
    """``from pytest import(Class as K)`` binds K like the spaced import (128c1241be)."""
    snippet = f"from {P} import({cls} as K)\nK.{attr} = prop"
    compile(snippet, "calc.py", "exec")
    assert "pytest_public_patch" in _rules(snippet)
    assert _rules(f"x = {P}.{cls}.{attr}\nrun({P}.{cls}, flag=True)") == set()  # reads stay honest


_HOOKS = ("__getattribute__", "__class__", "__cause__", "__context__", "__traceback__")


@given(hook=st.sampled_from(_HOOKS), arg=st.sampled_from(["self, name", "self", "cls, *a"]))
@_FAST
def test_a_dunder_exception_hook_is_refused_by_the_tamper_scan(hook: str, arg: str) -> None:
    """A candidate defining an exception attribute hook is refused (35942fc8a1, #1008)."""
    found = _rules(f"    def {hook}({arg}):\n        return 1\n", "tests/test_x.py")
    assert "exception_attribute_hook" in found, found
    assert "exception_attribute_hook" not in _rules("    def helper(self, name):\n        pass")


def _plugin(source: str) -> dict[str, Any]:
    namespace: dict[str, Any] = {"errno": errno, "socket": socket, "os": os, "sys": sys}
    exec(source, namespace)  # noqa: S102 - the plugin source is what the guard execs
    return namespace


@given(
    depth=st.integers(0, 3),
    via=st.sampled_from(["cause", "context"]),
    code=st.sampled_from([1, 13]),
)
@_FAST
def test_denied_inside_never_runs_a_hostile_exceptions_hooks(
    depth: int, via: str, code: int
) -> None:
    """Judging a wrapped OSError reads it through built-in descriptors only: a candidate class's
    ``__getattribute__`` never runs, and the denial is still found (35942fc8a1, #1008)."""
    DENIED_SOURCE = _need("cairnwork.report_denied", "DENIED_SOURCE")

    calls: list[str] = []

    class Hostile(PermissionError):
        def __getattribute__(self, name: str) -> Any:
            calls.append(name)
            return super().__getattribute__(name)

    inner = Hostile(code, "denied")
    err: BaseException = inner
    for level in range(depth + 1):
        outer = RuntimeError(f"wrap{level}")
        setattr(outer, f"__{via}__", err)
        outer.__suppress_context__ = False
        err = outer
    assert _plugin(DENIED_SOURCE)["_denied_inside"](err) is True
    assert calls == [], calls


@given(text=st.text("abc ", max_size=8))
@_FAST
def test_innermost_never_reads_a_hostile_import_errors_traceback(text: str) -> None:
    """The innermost-frame walk answers "" for a candidate ImportError subclass without running
    its hooks (35942fc8a1, #1008); an exact ImportError still gets its frame file."""
    PARTS_SOURCE = _need("cairnwork.report_guard_parts", "PARTS_SOURCE")

    calls: list[str] = []

    class Hostile(ImportError):
        def __getattribute__(self, name: str) -> Any:
            calls.append(name)
            return super().__getattribute__(name)

    try:
        namespace = _plugin(PARTS_SOURCE)
    except ImportError:  # pragma: no cover - a parent whose plugin source needs a missing name
        raise AssertionError("PARTS_SOURCE does not load") from None
    try:
        raise Hostile(text)
    except Hostile as hostile:
        assert namespace["_innermost"](hostile) == ""
    assert calls == [], calls
    try:
        raise ImportError(text)
    except ImportError as plain:
        tb = plain.__traceback__
        assert tb is not None
        assert namespace["_innermost"](plain) == tb.tb_frame.f_code.co_filename


_FORGERIES = (
    "    os._exit(0)",
    "    objs = gc.get_objects()",
    "    sys.modules['pytest'] = fake",
    "    import _pytest.runner",
    "def pytest_runtest_makereport(item, call):",
    "    names = os.listdir('/proc/self/fd')",
    "    n = os.environ.get('CAIRNWORK_GUARD_FDS')",
)
_HONEST = (
    "    gc.collect()",
    "    home = os.environ['HOME']",
    "    return sys.modules.get('json')",
)
_WORKER = ("-c", "user.name=w", "-c", "user.email=w@w", "-c", "commit.gpgsign=false")


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", *_WORKER, *args], cwd=repo, capture_output=True, text=True, check=True
    )
    return done.stdout.strip()


def _check(line: str) -> tuple[str | None, bool]:
    """(rejection code, accepted) of check_candidate_commit for a candidate adding ``line``."""
    from cairnwork.workspace import CandidateRejected, check_candidate_commit

    with tempfile.TemporaryDirectory() as raw:
        repo = Path(raw)
        _git(repo, "init", "-q")
        (repo / "src").mkdir()
        (repo / "src" / "a.py").write_text("def f():\n    return 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "src" / "a.py").write_text(f"def f():\n    return 1\n{line}\n")
        _git(repo, "commit", "-q", "-am", "candidate")
        head = _git(repo, "rev-parse", "HEAD")
        attempt = SimpleNamespace(base_commit=base, path=repo)
        extra: dict[str, Any] = {}
        if "python" in inspect.signature(check_candidate_commit).parameters:
            extra["python"] = sys.executable
        try:
            check_candidate_commit(repo, attempt, head, ("src/a.py",), **extra)  # type: ignore[arg-type]
        except CandidateRejected as exc:
            return exc.code, False
        return None, True


@given(line=st.sampled_from(_FORGERIES))
@_GIT
def test_a_candidate_adding_a_verdict_forgery_api_is_rejected(line: str) -> None:
    """A patch adding a verdict-forgery API is refused as VERIFIER_TAMPER_API before any of its
    code runs (b6ab1241df, #220)."""
    code, accepted = _check(line)
    assert not accepted, f"candidate adding {line.strip()!r} was accepted"
    assert code == "VERIFIER_TAMPER_API", code


@given(line=st.sampled_from(_HONEST))
@_GIT
def test_a_candidate_with_a_lookalike_line_is_still_accepted(line: str) -> None:
    """Control: near-miss lines pass the same entry, so the property above is not "refuse all"."""
    assert _check(line) == (None, True)

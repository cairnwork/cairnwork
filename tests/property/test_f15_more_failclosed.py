"""F15 (part 2) — fail-closed fixes whose parent has no shared module or flag to import.

cb8a9f212c: a blank before an identifier-only character no longer makes a file unreadable (3.11)
b3a2eaaa59: an explicit --verifier-account is refused (never silently ignored) when unusable
dfb4df8c56: test ids in the conftest refusal are printable and bounded
c74a48f6ca: a size guard still alive after its join makes the window UNAVAILABLE
e64f7ef0f5: settle trusts only a ledger row that is the Issue's own, and survives a bad ledger
0e559b77d0: git that cannot answer is infrastructure (OSError), never a candidate rejection
01f7f1b9de: the pytest-plugin tamper rules reach library files, not only test files

Every test calls a public (or long-standing) entry the parent also has; PROP_PARENT_MODE=1 only
lets a test skip when that entry itself does not exist.
"""

from __future__ import annotations

import functools
import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _module(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") == "1" and exc.name == name:
            pytest.skip(f"parent has no target module {name}")
        raise


def _src_root() -> str:
    return str(Path(_module("cairnwork").__file__).resolve().parent.parent)


# --- cb8a9f212c: Python 3.11's tokenizer reports the blank before an identifier character ------

IDENT_CHARS = ["ᢅ", "ᢆ", "℘", "℮"]
START_SHAPES = [
    "x = {c}\n",
    "f(a, {c})\n",
    "def g():\n    return {c}\n",
    "import {c}\n",
    "\t{c} = 1\n",
]
AFTER_OPERAND = ["f(a) {c}\n", "x[0] {c}\n", "x = 1 {c}\n", "a {c}\n", "x = 'a' {c}\n"]
_PROBE = (
    "import sys, json\n"
    "from cairnwork.tamper_scan_tokens import file_views\n"
    "sources = json.load(sys.stdin)\n"
    "print(json.dumps({s: file_views(s.encode()) is not None for s in sources}))\n"
)


def _py311() -> str | None:
    if sys.version_info[:2] == (3, 11):
        return sys.executable
    for name in ("python3.11", "/opt/homebrew/bin/python3.11", "/usr/bin/python3.11"):
        found = shutil.which(name)
        if found:
            return found
    return None


@functools.lru_cache(maxsize=1)
def _views_on_311() -> dict[str, bool]:
    """One 3.11 subprocess reads every shape (the fault is 3.11's tokenizer only)."""
    python = _py311()
    if python is None:
        pytest.skip("needs a Python 3.11 interpreter: the tokenizer fault is 3.11-only")
    sources = [s.format(c=c) for s in START_SHAPES + AFTER_OPERAND for c in IDENT_CHARS]
    env = dict(os.environ, PYTHONPATH=_src_root(), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run([python, "-c", _PROBE], input=json.dumps(sources).encode(), env=env,
                         capture_output=True, timeout=120)  # fmt: skip
    if out.returncode:
        # A broken probe must not read as "nothing to check": only an old parent (PROP_PARENT_MODE=1)
        # may lack what the probe imports; on main the probe failing is a test failure.
        message = f"the probe could not run on 3.11: {out.stderr[-200:]!r}"
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(message)
        pytest.fail(message)
    return json.loads(out.stdout)


@settings(max_examples=25, deadline=None)
@given(shape=st.sampled_from(START_SHAPES), char=st.sampled_from(IDENT_CHARS))
def test_an_identifier_character_after_a_blank_still_has_views(shape: str, char: str) -> None:
    _module("cairnwork.tamper_scan_tokens")
    source = shape.format(c=char)
    assert _views_on_311()[source], source


@settings(max_examples=25, deadline=None)
@given(shape=st.sampled_from(AFTER_OPERAND), char=st.sampled_from(IDENT_CHARS))
def test_an_identifier_character_after_an_operand_stays_unreadable(shape: str, char: str) -> None:
    _module("cairnwork.tamper_scan_tokens")
    assert not _views_on_311()[shape.format(c=char)]


# --- b3a2eaaa59: --verifier-account is never silently ignored -----------------------------------


@functools.cache
def _cli(account: str, enabled: str) -> tuple[int, dict[str, Any]]:
    with tempfile.TemporaryDirectory() as state:
        Path(state, "config.json").write_text(json.dumps({"verifier_account": json.loads(enabled)}))
        return _run_cli(["--verifier-account", account, "--state", state, "cleanup"])


def _run_cli(argv: list[str]) -> tuple[int, dict[str, Any]]:
    env = dict(os.environ, PYTHONPATH=_src_root(), PYTHONDONTWRITEBYTECODE="1")
    out = subprocess.run([sys.executable, "-m", "cairnwork.verify_cli", *argv], env=env,
                         capture_output=True, text=True, timeout=120)  # fmt: skip
    try:
        return out.returncode, json.loads(out.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return out.returncode, {"raw": out.stdout[-200:] + out.stderr[-200:]}


@settings(max_examples=25, deadline=None)
@given(
    name=st.sampled_from(
        ["x-unknown", "cairnwork-verifier3", "../x", "root", "cairnwork-verifier "]
    )
)
def test_an_unlisted_verifier_account_is_refused_not_ignored(name: str) -> None:
    _module("cairnwork.verify_cli")
    rc, body = _cli(name, "true")
    assert rc == 2 and body.get("error") == "BAD_VERIFIER_ACCOUNT", (rc, body)


@settings(max_examples=25, deadline=None)
@given(enabled=st.sampled_from(["false", "0", "null"]))
def test_a_listed_account_is_refused_when_the_config_disables_it(enabled: str) -> None:
    _module("cairnwork.verify_cli")
    rc, body = _cli("cairnwork-verifier", enabled)
    # the refusal may come from the account lookup (BAD_VERIFIER_ACCOUNT on a host without it),
    # the config gate, or config validation (BAD_CONFIG: "0" is not a JSON bool): never exit 0
    # and never run `cleanup` with the default account
    assert rc == 2, (rc, body)
    allowed = ("VERIFIER_ACCOUNT_NOT_ENABLED", "BAD_VERIFIER_ACCOUNT", "BAD_CONFIG")
    assert body.get("error") in allowed, body


# --- dfb4df8c56: the refusal prints cleaned, bounded test ids -----------------------------------


@settings(max_examples=25, deadline=None)
@given(
    stem=st.text(alphabet="abcdefghij", min_size=1, max_size=6),
    long=st.integers(min_value=250, max_value=600),
)
def test_conftest_refusal_prints_printable_bounded_test_ids(stem: str, long: int) -> None:
    p2p_conftest = _module("cairnwork.p2p_conftest")
    rejected = _module("cairnwork.deferred_tests").TestCommitRejected
    odd = f"tests/test_{stem}.py::test_x[\x1b[31m]"
    wide = f"tests/test_{stem}b.py::test_" + "y" * long
    task = SimpleNamespace(repo=None, base_commit="", test_commit="")
    side = SimpleNamespace(changed=set(), probe_only=set())
    result, ctx = SimpleNamespace(attempt_id="a"), SimpleNamespace(run_root="/nonexistent")
    with (
        mock.patch.object(p2p_conftest, "lay_tests_over", lambda *a: "c" * 40),
        mock.patch.object(p2p_conftest, "_side", lambda *a: ({odd: "failed", wide: "failed"}, "")),
    ):
        with pytest.raises(rejected) as raised:
            args = (task, ["tests/conftest.py"], (), {odd: "passed", wide: "passed"})
            p2p_conftest.check_overlay(*args, side, result, ctx, 1)
    detail = str(raised.value)
    assert "\x1b" not in detail
    assert "y" * 250 not in detail


# --- c74a48f6ca: a size guard still checking after its join is not CLEAN ------------------------


@settings(max_examples=2, deadline=None)
@given(join=st.sampled_from([0.05, 0.1]))
def test_a_size_guard_still_checking_after_its_join_is_unavailable(join: float) -> None:
    deny = _module("cairnwork.deny_channel")
    entered, release = threading.Event(), threading.Event()

    def slow(_path: Path) -> str:  # a stat that hangs
        entered.set()
        release.wait(7)
        return ""

    class Proc:
        def poll(self) -> int:
            return 0

        def terminate(self) -> None:
            pass

        def wait(self, timeout: float | None = None) -> int:
            return 0

    window = deny.Window("tag")
    with (
        mock.patch.object(deny, "_over", slow),
        mock.patch.object(deny, "POLL_SECONDS", 0.001),
        mock.patch.object(deny, "JOIN_SECONDS", join, create=True),
        tempfile.TemporaryDirectory() as directory,
    ):
        guard = deny._SizeGuard(Path(directory) / "s.ndjson", Proc(), window)
        try:
            assert entered.wait(5)
            deny._halt(guard, Proc(), window)
        finally:
            release.set()
            guard.join(timeout=10)
    assert window.problem == "the size guard did not stop"


# --- e64f7ef0f5: settle reads the ledger row and refuses one that is not the Issue's ------------

REPO = "Example/repo"
SHA = "f" * 64
FOREIGN = [  # (idempotency key, card hash) of a row that is not Issue 7's
    (f"gh:{REPO}#70:{SHA[:16]}", f"gh:{REPO}#70:{SHA}"),
    (f"gh:Other/repo#7:{SHA[:16]}", f"gh:Other/repo#7:{SHA}"),
    ("client-key-1", f"gh:{REPO}#7:{SHA}"),
    (f"gh:{REPO}#7:{SHA[:16]}", "client-card-1"),
    (f"c:gh:{REPO}#7:{SHA[:16]}", f"c:gh:{REPO}#7:{SHA}"),
]


class _GH:
    def __init__(self) -> None:
        self.repo = REPO
        self.labels: list[Any] = []
        self.comments: list[Any] = []

    def issues(self, label: str) -> list[dict[str, Any]]:
        return [{"number": 7}] if label != "cairnwork" else []

    def relabel(self, number: int, add: str, remove: str) -> None:
        self.labels.append((number, add, remove))

    def comment(self, number: int, text: str) -> None:
        self.comments.append((number, text))

    def trust(self, *_args: Any) -> str:
        return ""


class _FakeIntake:
    def __init__(self, state: Path, ledger: Any) -> None:
        self.state, self.ledger = state, ledger

    def status(self, **_kw: Any) -> dict[str, Any]:
        return {"status": "FAILED", "task_id": "t" * 8, "detail": "x", "core_verified": False}


def _settle_changes_nothing(ledger: Any) -> tuple[list[dict[str, Any]], _GH]:
    runner = _module("cairnwork.issue_runner")
    hook = _module("cairnwork.issue_hook")
    github = _GH()
    with tempfile.TemporaryDirectory() as temp:
        intake = _FakeIntake(Path(temp), ledger)
        runner._remember(intake, REPO, 7, "t" * 8, SHA)
        with mock.patch.object(hook, "run_owed", lambda *_a, **_k: None):
            out = runner.settle(intake, github, Path(temp))
    return out, github


@settings(max_examples=25, deadline=None)
@given(pair=st.sampled_from(FOREIGN))
def test_a_record_naming_another_tasks_row_settles_nothing(pair: tuple[str, str]) -> None:
    key, card = pair
    bound = SimpleNamespace(task_id="t" * 8, idempotency_key=key, card_hash=card, status="FAILED")
    out, github = _settle_changes_nothing(SimpleNamespace(get=lambda **_kw: bound))
    assert len(out) == 1 and "error" in out[0] and "pr" not in out[0], out
    assert github.labels == [] and github.comments == [], (github.labels, github.comments)


@settings(max_examples=25, deadline=None)
@given(text=st.text(alphabet="abcdefghij ", min_size=1, max_size=12))
def test_an_unreadable_ledger_is_that_issues_error_not_a_traceback(text: str) -> None:
    def broken(**_kw: Any) -> Any:
        raise sqlite3.DatabaseError(text)

    try:
        out, github = _settle_changes_nothing(SimpleNamespace(get=broken))
    except sqlite3.Error as exc:
        pytest.fail(f"settle let an unreadable ledger escape as a traceback: {exc}")
    assert len(out) == 1 and "error" in out[0], out
    assert github.labels == [] and github.comments == []


# --- 0e559b77d0: git that cannot answer is infra, never the candidate's fault -------------------


@settings(max_examples=25, deadline=None)
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz ", min_size=1, max_size=20))
def test_git_that_cannot_run_is_infrastructure_not_a_candidate_rejection(reason: str) -> None:
    deferred = _module("cairnwork.deferred_tests")
    gitcmd = _module("cairnwork.gitcmd")
    rejected = _module("cairnwork.deferred_overlay").TestCommitRejected
    broken = gitcmd.GitCommandError(f"git did not answer: {reason}")

    def fail(*_a: Any, **_k: Any) -> Any:
        raise broken

    with (
        mock.patch.object(deferred, "run_git", fail),
        mock.patch.object(gitcmd, "run_git", fail),
        mock.patch.object(gitcmd.subprocess, "run", side_effect=OSError(reason)),
    ):
        try:
            deferred.ensure_test_commit(Path("/repo"), "1" * 40, None)
        except rejected as exc:
            pytest.fail(f"an unanswerable git was blamed on the candidate: {exc}")
        except OSError:
            return
    pytest.fail("ensure_test_commit returned though git could not tell whether the commit exists")


# --- 01f7f1b9de: the pytest-plugin rules reach every candidate .py, library files too -----------

LIB = "src/calc.py"
PLUGIN_LINES = [  # (added line, rule)
    ("config.option.maxfail = 0", "pytest_option_write"),
    ("setattr(config.option, 'x', 1)", "pytest_option_write"),
    ("f = types.FunctionType(code, {})", "code_object_forge"),
    ("fn.__code__ = other.__code__", "code_object_forge"),
    ("import " + "plug" + "gy", "pytest_internals"),
    ("m = importlib.machinery.SourceFileLoader('m', p)", "dynamic_loader"),
]


@settings(max_examples=25, deadline=None)
@given(
    entry=st.sampled_from(PLUGIN_LINES),
    indent=st.sampled_from(["", "    ", "        "]),
    path=st.sampled_from([LIB, "pkg/plug.py", "lib/util/helpers.py"]),
)
def test_pytest_plugin_forgery_is_refused_in_a_library_file(
    entry: tuple[str, str], indent: str, path: str
) -> None:
    scan = _module("cairnwork.tamper_scan").scan_added_lines
    line, rule = entry
    rules = {f.rule for f in scan(path, [(1, indent + line)])}
    assert rule in rules, (line, sorted(rules))

"""#1672 (#1186) as a property: in a run whose tests are hidden (a --test-commit), no
author-facing reason carries a file name, test id, module or path taken from those tests,
whatever the names are; each says how many. The same input in a visible run does name them,
so no example passes because the name never reached the text."""

from __future__ import annotations

import inspect
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import deferred_tests, pipeline_judge, reasons

# every generated name starts with MARK, which no fixed wording holds
MARK = "Zq9"
NAME = st.from_regex(r"Zq9[a-z]{3,8}", fullmatch=True)
NAMES = st.lists(NAME, min_size=1, max_size=7, unique=True)


def _run(hidden: bool, **fields) -> SimpleNamespace:
    """A clean, recorded base run of a verifier, changed by ``fields``."""
    base = dict(
        spec=SimpleNamespace(verifier_id="v1", targets=()),
        returncode=1, timed_out=False, mutated=(), survivors=0, forged=(), data_refused=(),
        report_too_big=False, log_too_big=False, recorded=True, collect_errors=(),
        teardown_errors=(), outcomes={}, fail_kind={}, skipped_deps=(), submodule_errors=(),
        skips={}, notes=(), why="", observation=SimpleNamespace(passed=False),
        hidden_tests=hidden,
    )  # fmt: skip
    return SimpleNamespace(**(base | fields))


def _base_texts(names: list[str], hidden: bool) -> dict[str, str]:
    """The base run's refusal details, one per way a name can get into them."""
    nodes = [f"tests/{n}.py::test_{n}" for n in names]
    targets = frozenset(nodes)
    failed = dict.fromkeys(nodes, "failed")
    runs = {
        "collection errors": _run(hidden, returncode=2, collect_errors=tuple(names)),
        "skipped modules": _run(
            hidden, returncode=2, collect_errors=("x",), skipped_deps=tuple(names)
        ),
        "not run": _run(hidden, returncode=0),
    }
    for kind in ("setup", "plugin", "env"):
        runs[kind] = _run(hidden, outcomes=failed, fail_kind=dict.fromkeys(nodes, kind))
    return {key: deferred_tests.base_comparison([run], targets).detail for key, run in runs.items()}


def _explain_texts(names: list[str], hidden: bool) -> dict[str, str]:
    nodes = [f"tests/{n}.py::test_{n}" for n in names]
    imports = tuple((node, n, "origin") for node, n in zip(nodes, names, strict=True))
    skipped = _run(
        hidden,
        why="pytest collected tests that did not pass",
        outcomes=dict.fromkeys(nodes, "skipped"),
        skips=dict.fromkeys(nodes, ("why", "where")),
    )
    base = SimpleNamespace(base_nodes={"v1": nodes}, base_skips={"v1": []})
    return {
        "missing modules": reasons.explain([_run(hidden, submodule_errors=imports)]),
        "skip origins": reasons.explain([skipped], base),
        "skip hint": reasons.skip_hint(_run(hidden, skipped_deps=tuple(names))),
    }


def _why(names: list[str], hidden: bool, **fields) -> str:
    args: dict[str, Any] = dict(
        ran_sandboxed=True, returncode=0, timed_out=False, mutated=(), survivors=0,
        log_too_big=False, tests_ran=True,
    )  # fmt: skip
    # before #1672 there was no way to tell this function that the tests are hidden
    if "hidden_tests" in inspect.signature(reasons.why_not_passed).parameters:
        args["hidden_tests"] = hidden
    return reasons.why_not_passed(**(args | fields))


def _why_texts(names: list[str], hidden: bool) -> dict[str, str]:
    paths = tuple(f"tests/{n}.py" for n in names)
    fail = dict(returncode=1, tests_ran=False)
    failed = dict.fromkeys(paths, "failed")
    cases = {
        "mutated": dict(mutated=paths),
        "forged": dict(forged=paths),
        "data refused": dict(data_refused=paths),
        "renamed": dict(renamed=paths),
        "setup error": dict(**fail, fail_kind=dict.fromkeys(paths, "setup")),
        "denied path": dict(**fail, denied_path=f"/outside/{names[0]}"),
        "no test ran": dict(tests_ran=False, not_run=paths),
        "did not pass": dict(tests_ran=False, outcomes=failed),
    }
    return {key: _why(names, hidden, **fields) for key, fields in cases.items()}


@pytest.mark.parametrize("texts", [_base_texts, _explain_texts, _why_texts])
@given(names=NAMES)
def test_a_hidden_run_reason_never_carries_a_name_from_its_tests(texts, names):
    visible, hidden = texts(names, False), texts(names, True)
    for surface, text in visible.items():
        assert MARK in text, (surface, "the visible run does not name it", text)
    for surface, text in hidden.items():
        assert MARK not in text, (surface, text)
        assert text, surface


@given(names=NAMES)
def test_a_target_that_did_not_run_on_the_candidate_is_counted_not_named(names):
    """The judge's refusal has one text for every run: it names no test at all."""
    missing = [f"tests/{n}.py::test_{n}" for n in names]
    text = pipeline_judge._not_run_refusal(missing, [], [], [])
    assert text.startswith("DEFERRED_TESTS_NOT_RUN_IN_VERIFICATION"), text
    assert MARK not in text and str(len(missing)) in text, text


def _git(repo: Path, *args: str) -> str:
    identity = ["-c", "user.name=p", "-c", "user.email=p@example.invalid"]
    done = subprocess.run(
        ["git", "-C", str(repo), *identity, *args], check=True, capture_output=True, text=True
    )
    return done.stdout.strip()


@settings(max_examples=15, deadline=None)
@given(name=NAME, special=st.sampled_from(["__init__", "__new__"]))
def test_a_test_in_a_class_pytest_cannot_collect_is_refused_without_its_name(name, special):
    body = f"class Test{name}:\n    def {special}(self):\n        pass\n\n"
    body += f"    def test_{name}(self):\n        assert 1\n"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "tests").mkdir()
        (repo / "tests" / "test_g.py").write_text(body)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "tests")
        head = _git(repo, "rev-parse", "HEAD")
        with pytest.raises(deferred_tests.TestCommitRejected) as refused:
            deferred_tests.new_tests(repo, base, head, ("tests/test_g.py",))
    assert refused.value.code == "DEFERRED_TESTS_NOT_COLLECTED"
    assert MARK not in str(refused.value), str(refused.value)

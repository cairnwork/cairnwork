"""F10 parent-shim properties: P2P bug-fix commits that earlier rounds marked UNPORTABLE.

p2p's public entries changed argument lists over time (run_root, then ctx; _probe, plan_p2p,
run_plan, base_env_check), so every call goes through ``call_named``: each parameter gets the
value of the same name, and the property runs unchanged on main and on C^. Each test is RED on
C^ by assertion and green on main.

  b0a89c0253  _base_tests follows the base's configured python_files
  eae2b8a1cc  an unclean base probe is unusable; passing targets keep the probe order
  7842746e5c  an early-stopped probe is unusable; an unnameable base test file is refused
  82a3176ce4  module-dir selecting nothing falls back to the whole base
  edf39d9a45  a file under a directory pytest skips is refused too
  1905e35958  a verify call without deferred tests is not turned UNCOMPARABLE by either
  804abdf276  a P2P pass after a re-run is flagged; first-run failing ids are printable, bounded

INEXPRESSIBLE: 289044653e (cairnwork.p2p, p2p_selection and the whole feature are created by the
fix), 0527528831 (docstring and ISSUE_INTAKE.md wording only, no behaviour).
"""

from __future__ import annotations

import os
import tempfile
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import assume, example, given, settings
from hypothesis import strategies as st

from parent_shim_kit import call_named, commit, new_repo, run_record

PROP = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None
)
_WORD = st.from_regex(r"[a-z][a-z0-9_]{0,7}", fullmatch=True)


def _uncomparable() -> type[Exception]:
    """The base-uncomparable exception; commits before it was named raised another type."""
    return getattr(
        import_module("cairnwork.deferred_tests"), "BaseUncomparable", Exception
    )


def _p2p() -> Any:
    return import_module("cairnwork.p2p")


def _base_task(repo: Path, base: str, **extra: Any) -> SimpleNamespace:
    return SimpleNamespace(repo=repo, base_commit=base, test_roots=("tests",), **extra)


def _probe(p2p: Any, record: Any, tmp: Path) -> tuple[Any, str]:
    task = SimpleNamespace(
        repo=Path("."), base_commit="b", test_commit="", attempt_id="a"
    )
    result = SimpleNamespace(attempt_id="a", logs=[])
    ctx = SimpleNamespace(run_root=tmp, python=None, account=None)
    with patch.object(p2p, "run_verifiers", lambda *a, **k: (record,)):
        return call_named(
            p2p._probe, task=task, files=("tests/test_x.py",), run_root=tmp, result=result,
            verifying=ctx, ctx=ctx, budget=1,
        )  # fmt: skip


@PROP
@given(word=_WORD.filter(lambda w: w != "test"), stem=_WORD)
def test_b0a89c0253_base_tests_follow_configured_python_files(
    word: str, stem: str
) -> None:
    p2p = _p2p()
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        base = commit(
            repo,
            {
                "pytest.ini": f"[pytest]\npython_files = {word}_*.py\n",
                f"tests/{word}_{stem}.py": "def test_a(): pass\n",
                f"tests/test_{stem}.py": "def test_b(): pass\n",
            },
        )
        assert p2p._base_tests(_base_task(repo, base), frozenset()) == (
            f"tests/{word}_{stem}.py",
        )


@PROP
@given(
    names=st.lists(_WORD, min_size=2, max_size=6, unique=True),
    unclean=st.sampled_from(["survivors", "mutated"]),
)
@example(names=["b", "a"], unclean="survivors")
def test_eae2b8a1cc_unclean_probe_and_probe_order(
    names: list[str], unclean: str
) -> None:
    p2p = _p2p()
    assume(names != sorted(names))
    outcomes = {f"tests/test_{name}.py::test_ok": "passed" for name in names}
    fn = getattr(p2p, "passing_targets", None) or p2p._passing_targets
    found = fn(outcomes)
    targets = found[0] if found and isinstance(found[0], tuple) else found
    assert tuple(targets) == tuple(
        f"tests/test_{name}.py" for name in names
    )  # probe order
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "run.log"
        log.write_text("probe\n")
        over = {"survivors": 1} if unclean == "survivors" else {"mutated": ("a.txt",)}
        record = run_record(
            str(log), collected=("t.py::t",), outcomes={"t.py::t": "passed"}, **over
        )
        got, why = _probe(p2p, record, Path(tmp))
        assert got is None and why == f"base-probe-{unclean}"


@PROP
@given(
    done=st.booleans(),
    stems=st.lists(_WORD, min_size=1, max_size=3, unique=True),
    extra=_WORD,
)
def test_7842746e5c_early_stopped_probe_is_unusable(
    done: bool, stems: list[str], extra: str
) -> None:
    p2p = _p2p()
    collected = tuple(f"t.py::{s}" for s in stems) + (f"t.py::{extra}_x",)
    ran = {f"t.py::{s}": "passed" for s in stems}
    with tempfile.TemporaryDirectory() as tmp:
        log = Path(tmp) / "run.log"
        log.write_text("probe\n")
        stopped = run_record(
            str(log), collected=collected, outcomes=ran, collection_finished=done
        )
        got, why = _probe(p2p, stopped, Path(tmp))
        assert got is None and why == "base-probe-incomplete"
        whole = run_record(str(log), collected=tuple(ran), outcomes=ran)
        assert _probe(p2p, whole, Path(tmp)) == (ran, "")


def _untargetable_cases(word: str, shape: str) -> str:
    return {
        "dotted": f"tests/{word}.v1/test_a.py",
        "unicode": f"tests/{word}é/test_a.py",
        "hidden": f"tests/.{word}/test_a.py",  # a directory pytest skips by default (edf39d9a45)
    }[shape]


@PROP
@given(word=_WORD, shape=st.sampled_from(["dotted", "unicode", "hidden"]))
def test_7842746e5c_and_edf39d9a45_unnameable_base_test_is_refused(
    word: str, shape: str
) -> None:
    p2p = _p2p()
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        base = commit(
            repo,
            {
                "tests/test_ok.py": "def test_a(): pass\n",
                _untargetable_cases(word, shape): "x\n",
            },
        )
        with pytest.raises(_uncomparable()) as caught:
            p2p._base_tests(_base_task(repo, base), frozenset())
        assert caught.value.comparison.code == "P2P_BASE_UNTARGETABLE"


@PROP
@given(stem=_WORD)
def test_82a3176ce4_module_dir_selecting_nothing_runs_the_whole_base(stem: str) -> None:
    p2p = _p2p()
    existing = (f"tests/unit/test_{stem}.py",)
    task = SimpleNamespace(
        allowed_files=("src/cairnwork/remote.py",), test_roots=("tests",), test_commit="",
        repo=Path("."), base_commit="base", attempt_id="a",
    )  # fmt: skip
    stubs = {
        "_base_tests": lambda *_a, **_k: existing,
        "conftest_files": lambda *_a: (),
        "name_rule": lambda *_a: None,
        "test_file_rule": lambda *_a: lambda _p: True,
        "_probe": lambda _t, files, *_a, **_k: ({f"{files[0]}::test_ok": "passed"}, ""),
        "collected_side": lambda *_a: SimpleNamespace(
            changed_files=frozenset(), changed=frozenset(), note=dict
        ),
        "check_overlay": lambda *_a: None,
    }
    result, ctx = (
        SimpleNamespace(attempt_id="a", logs=[]),
        SimpleNamespace(run_root=Path(".")),
    )
    with tempfile.TemporaryDirectory() as tmp:
        stack = [
            patch.object(p2p, name, stub, create=True) for name, stub in stubs.items()
        ]
        for patcher in stack:
            patcher.start()
        try:
            plan = call_named(
                p2p.plan_p2p, task=task, specs=(), test_files=(), mode="module-dir", budget=10,
                run_root=Path(tmp), result=result, verifying=ctx, ctx=ctx,
            )  # fmt: skip
        finally:
            for patcher in stack:
                patcher.stop()
    assert plan.spec is not None and plan.spec.targets == existing


def _env_task(repo: Path, base: str, with_tests: bool) -> SimpleNamespace:
    return SimpleNamespace(
        p2p_mode="whole-suite", test_commit="" if not with_tests else "hidden", test_roots=("tests",),
        allowed_files=("src/mod.py",), repo=repo, base_commit=base, import_paths=(), p2p_budget=1,
    )  # fmt: skip


def _env_check(p2p: Any, task: Any, tmp: Path, why: str, without_tests: bool) -> None:
    result = SimpleNamespace(attempt_id="a", logs=[])
    ctx = SimpleNamespace(run_root=tmp, python=None, account=None)
    near = ("tests/test_near.py",)
    stubs = {
        "name_rule": lambda *_a: None,
        "select_p2p_targets": lambda *_a, **_k: near,
        "_env_fingerprint": lambda _p: None,
        "_probe": lambda *_a, **_k: (None, why),
    }
    stack = [patch.object(p2p, name, stub, create=True) for name, stub in stubs.items()]
    for patcher in stack:
        patcher.start()
    try:
        call_named(
            p2p.base_env_check, task=task, run_root=tmp, result=result, verifying=ctx, ctx=ctx,
            without_tests=without_tests,
        )  # fmt: skip
    finally:
        for patcher in stack:
            patcher.stop()


@PROP
@given(
    word=_WORD,
    shape=st.sampled_from(["dotted", "unicode"]),
    why=st.just("base-probe-incomplete"),
)
def test_1905e35958_verify_without_tests_is_not_blocked_by_env_check(
    word: str, shape: str, why: str
) -> None:
    p2p = _p2p()
    with tempfile.TemporaryDirectory() as tmp:
        repo = new_repo(Path(tmp) / "r")
        files = {
            "tests/test_near.py": "def test_a(): pass\n",
            _untargetable_cases(word, shape): "x\n",
        }
        task = _env_task(repo, commit(repo, files), with_tests=False)
        for reason in (why, None):  # an early stop, then an unnameable file alone
            try:
                _env_check(p2p, task, Path(tmp), reason or "", without_tests=True)
            except _uncomparable() as exc:
                code = getattr(getattr(exc, "comparison", None), "code", "?")
                if reason is not None or "UNTARGETABLE" in code:
                    raise AssertionError(
                        f"no deferred tests: {code} must not hide a failure"
                    ) from exc
        dispatch = _env_task(repo, task.base_commit, with_tests=True)
        with pytest.raises(
            _uncomparable()
        ):  # with deferred tests both are still refused
            _env_check(p2p, dispatch, Path(tmp), why, without_tests=False)


_NAME = st.text(
    alphabet=st.characters(codec="utf-8", exclude_categories=("Cs",)),
    min_size=1,
    max_size=30,
)


@PROP
@given(
    names=st.lists(_NAME, min_size=1, max_size=3, unique=True),
    rerun_passes=st.booleans(),
    padding=st.integers(min_value=0, max_value=300),
)
@example(names=["t.py::t[\x00\n]"], rerun_passes=True, padding=0)
def test_804abdf276_rerun_is_flagged_and_first_run_ids_are_clean(
    names: list[str], rerun_passes: bool, padding: int
) -> None:
    p2p = _p2p()
    names = [name + "x" * padding for name in names]
    assume(any(not n.isprintable() or len(n) > 200 for n in names))
    first = SimpleNamespace(
        observation=SimpleNamespace(passed=False), plain_failure=True, returncode=1, ran=1,
        outcomes={f"t.py::{n}": "failed" for n in names}, timed_out=False, mutated=(),
        survivors=0, nodes=(), missing=(),
    )  # fmt: skip
    second = SimpleNamespace(
        observation=SimpleNamespace(passed=rerun_passes), plain_failure=not rerun_passes,
        returncode=0, ran=1, outcomes={}, timed_out=False, mutated=(), survivors=0,
    )  # fmt: skip
    runs = iter((first, second))
    plan = p2p.P2PPlan({"applied": "module-dir"}, SimpleNamespace(), 5)
    task = SimpleNamespace(repo=Path("."), attempt_id="a")
    ctx = SimpleNamespace(run_root=Path("."), python=None, account=None)
    result = SimpleNamespace(attempt_id="a", logs=[])
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(p2p, "_run_once", lambda *_a, **_k: next(runs), create=True),
    ):
        _runs, rule = call_named(
            p2p.run_plan, plan=plan, task=task, judged="j", run_root=Path(tmp), result=result,
            verifying=ctx, ctx=ctx,
        )  # fmt: skip
    assert rule.get("p2p_rerun_passed") is rerun_passes
    assert all(n.isprintable() and len(n) <= 200 for n in rule["rerun"]["failed"])

"""F06 verifier/account/intake rejection properties.

Family rule: inputs Core would reject are refused before verification with stable reasons;
inputs that cannot pass never produce PASS. Reviewed source members: 55c12b584b (#490),
ccad8172a1 (#1353), 49dfd6d236 (#115/#127), 8029dc4e8d (#923), and 69387b45f7 (#293).

This file covers Core-compatible verifier IDs, malformed base commit IDs at the public candidate
verification entry (the base is refused before the intake is touched, whatever the refusal code),
invalid verifier argv, the low-entropy declaration classifier, non-finite notary rows, the dead-run
cleanup report (c965e7c896, #1791: 'cleaned' only when the scratch is gone) and the kill-target
guard of child_run (fda5d4b257, #1849: killpg is never sent to group <= 1 or our own). Properties
are family-level: a parent that fails one of them counts as caught even when that commit's own fix
is elsewhere. Not expressible: 08fb4fea64, ff6dabfd64, cdf91c1ca0 (parent predates every module
this file imports).
"""

from __future__ import annotations

import importlib
import json
import os
import string
import tempfile
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st


def _need(module: str) -> None:
    """Import lazily; only parent-mode absence of the target module or its package may skip."""
    try:
        importlib.import_module(module)
    except ModuleNotFoundError as exc:
        missing = exc.name
        belongs_to_target = missing == module or (
            missing is not None and module.startswith(f"{missing}.")
        )
        if os.environ.get("PROP_PARENT_MODE") == "1" and belongs_to_target:
            pytest.skip(f"parent mode lacks target module {module}")
        raise


@settings(max_examples=25, deadline=None)
@given(
    bad_id=st.one_of(
        st.just(""),
        st.text(max_size=80).map(lambda value: f" {value}"),
        st.text(max_size=80).map(lambda value: f"{value} "),
        st.text(max_size=80).map(lambda value: f"{value}\x00"),
        st.text(min_size=257, max_size=400).map(lambda value: value * 2),
    )
)
def test_core_rejected_verifier_ids_have_a_stable_refusal(bad_id: str) -> None:
    _need("cairnwork.verify_candidate_checks")
    from cairnwork.pipeline import TaskRejected
    from cairnwork.verify_candidate_checks import require_core_ids

    with pytest.raises(TaskRejected) as raised:
        require_core_ids(((bad_id, ()),))

    assert raised.value.code == "BAD_VERIFIER"
    assert str(raised.value) == (
        "BAD_VERIFIER: verifier ids must be distinct, non-empty, unpadded, without NUL "
        "and at most 512 UTF-8 bytes"
    )


@settings(max_examples=25, deadline=None)
@given(
    bad_base=st.one_of(
        st.text(max_size=39),
        st.text(min_size=41, max_size=80),
        st.just("g" + "0" * 39),
        st.none(),
        st.integers(),
    )
)
def test_malformed_base_is_refused_before_intake_or_verification(bad_base: Any) -> None:
    _need("cairnwork.verify_candidate")
    from cairnwork.intake import Intake
    from cairnwork.pipeline import TaskRejected
    from cairnwork.verify_candidate import verify_candidate

    intake = cast(Intake, object())
    refusal: BaseException | None = None
    try:
        verify_candidate(
            intake,
            repo=Path("."),
            base=bad_base,
            candidate="0" * 40,
            allowed_files=(),
            verifiers=(),
        )
    except Exception as exc:  # noqa: BLE001 - the property is WHICH refusal comes first
        refusal = exc

    # A bare object() intake must never be touched: any other exception type (for example an
    # AttributeError from reading the intake) means the base was not refused first.
    assert isinstance(refusal, TaskRejected), repr(refusal)
    assert refusal.code == "BAD_BASE"
    assert str(refusal) == "BAD_BASE: base_commit must be a 40-hex commit id"


@settings(max_examples=25, deadline=None)
@given(
    target=st.text(alphabet=string.ascii_letters + string.digits + "_-", max_size=80).map(
        lambda leaf: f"outside/{leaf}.py"
    )
)
def test_verifier_argv_outside_test_roots_is_always_refused(target: str) -> None:
    _need("cairnwork.verifier_spec")
    from cairnwork.verifier_spec import VerifierRejected, parse_verifier

    with pytest.raises(VerifierRejected) as raised:
        parse_verifier("probe", ["python3", "-m", "pytest", target])

    assert str(raised.value) == (f"VERIFIER_NOT_ALLOWED: probe: argument {target!r} is not allowed")


@settings(max_examples=25, deadline=None)
@given(answers=st.lists(st.sampled_from([True, False, None]), min_size=1, max_size=8))
def test_guessable_blackbox_answers_never_qualify_as_high_entropy(
    answers: list[bool | None],
) -> None:
    _need("cairnwork.blackbox_entropy")
    from cairnwork.blackbox import Case, Check, Declaration
    from cairnwork.blackbox_entropy import declaration_problems

    cases = tuple(
        Case(
            id=f"case-{index}",
            args="[]",
            kwargs="{}",
            expected=json.dumps(answer),
        )
        for index, answer in enumerate(answers)
    )
    declaration = Declaration(
        salt="0" * 64,
        checks=(Check("generated", "target", "subject", cases),),
    )

    assert declaration_problems(declaration) == ("LOW_ENTROPY:generated",)


@settings(max_examples=25, deadline=None)
@given(
    non_finite=st.floats(allow_nan=True, allow_infinity=True).map(
        lambda value: float("nan") if value < 0 else float("inf")
    )
)
def test_unhashable_core_request_is_never_read_as_verified(non_finite: float) -> None:
    _need("cairnwork.notary_verify")
    from cairnwork.notary_verify import _is_verified

    try:
        verified = _is_verified(
            200,
            "VERIFIED",
            "VALID",
            {},
            {"generated": non_finite},
            "not-the-request-digest",
        )
    except Exception as exc:
        raise AssertionError(f"a non-finite stored request raised {exc!r}") from exc
    assert not verified


_ATTEMPT_IDS = st.text(
    alphabet=string.ascii_letters + string.digits + "_-", min_size=1, max_size=24
).filter(lambda value: value[0].isalnum())


def _unlock_tree(root: Path) -> None:
    for path in [root, *root.rglob("*")]:
        if path.is_dir() and not path.is_symlink():
            path.chmod(0o700)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can remove a read-only directory")
@settings(max_examples=25, deadline=None)
@given(
    stuck=st.dictionaries(_ATTEMPT_IDS, st.booleans(), min_size=1, max_size=4),
)
def test_cleanup_reports_an_attempt_cleaned_only_if_its_scratch_is_gone(
    stuck: dict[str, bool],
) -> None:
    """A dead run's marker and scratch: 'cleaned' must mean the scratch dir and marker are gone."""
    _need("cairnwork.verify_candidate")
    from types import SimpleNamespace

    from cairnwork.intake import Intake
    from cairnwork.verify_candidate import cleanup

    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp) / "state"
        run_root = Path(tmp) / "run"
        run_root.mkdir()
        (state / "verify-runs").mkdir(parents=True)
        try:
            for attempt, is_stuck in stuck.items():
                (state / "verify-runs" / attempt).write_text("")
                work = state / "verify-scratch" / attempt
                (work / "sub").mkdir(parents=True)
                (work / "sub" / "file").write_text("x")
                if is_stuck:  # rmtree cannot unlink inside a read-only directory
                    (work / "sub").chmod(0o500)
            intake = SimpleNamespace(state=state, run_root=run_root, verifier_account=lambda: None)
            report = cleanup(cast(Intake, intake))
            for attempt in stuck:
                work = state / "verify-scratch" / attempt
                if attempt in report.get("cleaned", []):
                    assert not os.path.lexists(work), f"{attempt} reported cleaned, scratch remains"
                    assert not os.path.lexists(state / "verify-runs" / attempt)
        finally:
            _unlock_tree(state)


@settings(max_examples=25, deadline=None)
@example(own_group=False, group=0)
@example(own_group=False, group=1)
@example(own_group=False, group=2)
@example(own_group=False, group=-1)
@given(
    own_group=st.booleans(),
    group=st.one_of(st.integers(max_value=1), st.integers(min_value=2, max_value=2**22)),
)
def test_child_group_kill_never_signals_unsafe_process_groups(own_group: bool, group: int) -> None:
    """killpg(0|1|negative|our own group) would signal the desktop: never sent, os.killpg mocked."""
    _need("cairnwork.child_run")
    from unittest import mock

    from cairnwork import child_run

    target = os.getpgrp() if own_group else group
    safe = target > 1 and target != os.getpgrp()
    with mock.patch("os.killpg") as killpg:
        child_run._kill_child_group(target)  # pyright: ignore[reportPrivateUsage]

    assert killpg.called is safe

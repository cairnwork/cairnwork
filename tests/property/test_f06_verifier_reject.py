"""F06 verifier/account/intake rejection properties.

Family rule: inputs Core would reject are refused before verification with stable reasons;
inputs that cannot pass never produce PASS. Reviewed source members: 55c12b584b (#490),
ccad8172a1 (#1353), 49dfd6d236 (#115/#127), 8029dc4e8d (#923), and 69387b45f7 (#293).

This file covers Core-compatible verifier IDs, malformed base commit IDs at the public candidate
verification entry, invalid verifier argv, and the low-entropy declaration classifier. Other F06
members change process cleanup, account races, notary rows, runtime reach, sandbox evidence,
receipt binding, or environment behavior; those do not share a cheap input-only property at these
entry points and are intentionally left uncovered here.
"""

from __future__ import annotations

import importlib
import json
import os
import string
from pathlib import Path
from typing import Any, cast

import pytest
from hypothesis import given, settings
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
    with pytest.raises(TaskRejected) as raised:
        verify_candidate(
            intake,
            repo=Path("."),
            base=bad_base,
            candidate="0" * 40,
            allowed_files=(),
            verifiers=(),
        )

    assert raised.value.code == "BAD_BASE"
    assert str(raised.value) == "BAD_BASE: base_commit must be a 40-hex commit id"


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

    assert not _is_verified(
        200,
        "VERIFIED",
        "VALID",
        {},
        {"generated": non_finite},
        "not-the-request-digest",
    )

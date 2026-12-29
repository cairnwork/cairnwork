"""#2017 (Issue #2015): the pipeline's candidate run asks for the unusable-run label on every try,
with or without blackbox checks, and a ``run_verifiers`` caller that does not ask gets none."""

from __future__ import annotations

import inspect
from types import SimpleNamespace
from typing import Any, cast

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import pipeline_judge, verifiers
from cairnwork.verifier_account import AccountBusy

ATTEMPT = st.text(alphabet="abc019-", min_size=1, max_size=8)


@given(st.booleans(), st.booleans(), ATTEMPT)
@example(False, False, "a1")  # the plain candidate run
@example(True, False, "a1")  # behind blackbox checks
@example(False, True, "a1")  # asked again after a busy account
def test_every_try_of_the_candidate_run_asks_for_the_label(
    blackbox: bool, busy: bool, attempt: str
) -> None:
    """``_candidate_runs`` passes ``label_candidate=True`` to ``run_verifiers``, again on the
    retry after ``AccountBusy``, and returns that call's runs."""
    asked: list[tuple[str, Any]] = []
    runs = (object(),)

    def run_verifiers(*args: Any, **kwargs: Any) -> tuple[object]:
        asked.append((args[3], kwargs.get("label_candidate", False)))
        if busy and len(asked) == 1:
            raise AccountBusy("busy")
        return runs

    task = cast(Any, SimpleNamespace(blackbox=object() if blackbox else None))
    result = cast(Any, SimpleNamespace(attempt_id=attempt))
    none = cast(Any, None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline_judge, "run_verifiers", run_verifiers)
        got = pipeline_judge._candidate_runs(task, none, "c0", (), result)
    assert got is runs
    assert asked == [(f"{attempt}-v", True)] * (2 if busy else 1)


def test_a_caller_that_does_not_ask_gets_no_label() -> None:
    """``run_verifiers`` defaults ``label_candidate`` to ``False``."""
    parameter = inspect.signature(verifiers.run_verifiers).parameters["label_candidate"]
    assert parameter.default is False

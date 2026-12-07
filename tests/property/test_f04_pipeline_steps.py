"""F04 (5dd17fede3): the pipeline's step journal never ends the process on its own.

A crash drill is injected as an ``on_reach`` callback by its driver.  An environment variable
alone (CAIRNWORK_FAULT_AFTER) must not make the pipeline call ``os._exit``: production code that
reads a stray variable and kills itself is a hazard.  With a callback, every phase reaches it.
"""

import os
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP = settings(max_examples=25, deadline=None)
_PHASES = st.sampled_from(["WORKER_STARTED", "WORKER_DONE", "VERIFIED", "ATTEMPT_STARTED", "X1"])


def _steps_class() -> Any:
    try:
        from cairnwork import pipeline
    except ModuleNotFoundError:
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("cairnwork.pipeline not present in this revision")
        raise
    return pipeline._Steps


class _Journal:
    def __init__(self) -> None:
        self.rows: list[tuple[Any, ...]] = []

    def record(self, *row: Any) -> None:
        self.rows.append(row)


@PROP
@given(_PHASES, st.text(alphabet="abc", max_size=4))
def test_an_environment_variable_alone_never_ends_the_process(phase, detail):
    steps_class, journal, exits = _steps_class(), _Journal(), []

    def fake_exit(code: int) -> None:
        exits.append(code)
        raise AssertionError(f"os._exit({code}) called by the pipeline")

    with pytest.MonkeyPatch.context() as mp:
        mp.setenv("CAIRNWORK_FAULT_AFTER", phase)
        mp.setattr(os, "_exit", fake_exit)
        steps_class(journal, "task", "attempt").reach(phase, detail)
    assert not exits and journal.rows == [("task", "attempt", phase, detail, "")], (exits, journal)


@PROP
@given(st.lists(_PHASES, min_size=1, max_size=5))
def test_every_reached_phase_is_journaled_before_the_callback_sees_it(phases):
    steps_class = _steps_class()
    if "on_reach" not in getattr(steps_class, "__dataclass_fields__", {}):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("no on_reach callback in this revision")
        pytest.fail("_Steps has no on_reach callback")
    journal, seen = _Journal(), []
    steps = steps_class(journal, "task", "attempt", lambda p: seen.append((p, len(journal.rows))))
    for phase in phases:
        steps.reach(phase)
    assert seen == [(p, i + 1) for i, p in enumerate(phases)], seen

"""F05 — confined.execute signals the group while the leader is still unreaped (47c092760c).

A reaped leader frees its pgid for reuse, so signalling the group after the reap could hit an
unrelated process. The oracle is observed from outside: the state the leader is in at the moment
``_kill_group`` is called, and the exit status that must survive the unreaped wait.
"""

from __future__ import annotations

import inspect
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import confined

PROP = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _run(code: int) -> tuple[tuple, list]:
    states: list = []
    real = confined._kill_group

    def kill(pgid: int):
        # ps works on macOS and Linux (os.waitid is Linux only): "" reaped, "Z.." an unreaped zombie
        done = subprocess.run(
            ["ps", "-o", "stat=", "-p", str(pgid)], capture_output=True, text=True, timeout=30
        )
        states.append(done.stdout.strip() or "reaped")
        return real(pgid)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        env = {**os.environ, confined.RUN_TOKEN_VAR: "t-f05-confined"}
        with (
            mock.patch.object(confined, "_kill_group", kill),
            mock.patch.object(confined, "_sweep_survivors", lambda *_args: 0),
        ):
            extra: dict[str, Any] = (
                {"scope_roots": (tmp,)}
                if "scope_roots" in inspect.signature(confined.execute).parameters
                else {}
            )
            result = confined.execute(
                [sys.executable, "-c", f"raise SystemExit({code})"],
                work,
                env,
                10,
                Path(tmp) / "run.log",
                **extra,
            )
    return result, states


@PROP
@given(st.integers(min_value=0, max_value=9))
def test_the_group_is_signalled_before_an_exited_leader_is_reaped(code: int) -> None:
    result, states = _run(code)
    assert len(states) == 1, states
    assert states[0] != "reaped", "the leader was reaped first: its pgid was free to be reused"
    assert states[0].startswith("Z"), f"the exited leader should be a zombie, saw {states[0]!r}"
    assert result[:2] == (code, False)

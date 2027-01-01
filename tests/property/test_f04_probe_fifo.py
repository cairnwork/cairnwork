"""F04 retry: verifier account probes and lock fairness.

- d70031ede8 (#114): a process-list probe that fails or times out under load is asked again
  (up to three tries) before the account reports "cannot tell" (-1).
- 3a6fb6e0ce (#140): waiters for the account lock get it in arrival order, so none starves.
"""

import os
import subprocess
import tempfile
import threading
import time
from pathlib import Path
from typing import Any
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP = settings(max_examples=25, deadline=None)


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only PROP_PARENT_MODE=1 turns an absent target into a skip."""
    try:
        loaded = __import__(module, fromlist=["*"])
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


def _transient(kind: str) -> Any:
    if kind == "timeout":
        raise subprocess.TimeoutExpired("ps", 1)
    return subprocess.CompletedProcess(["ps"], 2, stdout="", stderr="ps: temporarily unavailable")


@PROP
@given(
    st.integers(min_value=0, max_value=2),
    st.integers(min_value=0, max_value=9),
    st.sampled_from(["timeout", "badexit"]),
)
def test_a_slow_process_list_probe_is_asked_again_before_it_counts_as_unknown(
    failures, running, kind
):
    """Fewer failures than the retry budget still yield the real process count."""
    account_cls = _need("cairnwork.verifier_account", "VerifierAccount")
    calls = {"n": 0}

    def fake_run(*_args: Any, **_kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] <= failures:
            return _transient(kind)
        out = "".join(f"{100 + i} 1\n" for i in range(running))
        return subprocess.CompletedProcess(["ps"], 0 if running else 1, stdout=out, stderr="")

    with mock.patch("cairnwork.verifier_account.subprocess.run", fake_run):
        counted = account_cls(user="nobody", root=Path("/nonexistent")).count()
    assert counted == running, (failures, running, kind, counted)


@PROP
@given(st.integers(min_value=3, max_value=6), st.sampled_from(["timeout", "badexit"]))
def test_a_probe_that_keeps_failing_stays_unknown_and_is_bounded(failures, kind):
    """The retry has a bound: a probe that never answers reads -1 after a few tries."""
    account_cls = _need("cairnwork.verifier_account", "VerifierAccount")
    calls = {"n": 0}

    def fake_run(*_args: Any, **_kwargs: Any) -> Any:
        calls["n"] += 1
        return _transient(kind)

    with mock.patch("cairnwork.verifier_account.subprocess.run", fake_run):
        counted = account_cls(user="nobody", root=Path("/nonexistent")).count()
    assert counted == -1 and 1 <= calls["n"] <= 3 and failures >= 3, calls


def _wait_for_tickets(queue: Path, arrived: int) -> None:
    """Return once ``arrived`` waiters hold a ticket: that, not thread start, is the arrival order.

    A loaded machine can run a later thread first. Trees before the ticket queue have no such
    directory; there the start times are all there is."""
    if not queue.is_dir():
        return
    deadline = time.monotonic() + 20
    while sum(name[:1].isdigit() for name in os.listdir(queue)) < arrived:
        assert time.monotonic() < deadline, "a waiter never took a ticket"
        time.sleep(0.001)


def _one_round(account_cls: Any, waiters: int, hold: float) -> tuple[list[int], list[str]]:
    order: list[int] = []
    errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="f04-fifo-") as root:
        account = account_cls(user="nobody", root=Path(root))

        def wait_then_hold(index: int) -> None:
            try:
                with account.exclusive(timeout=20):
                    order.append(index)
                    time.sleep(0.01)
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))

        with account.exclusive(timeout=20):
            pool = [threading.Thread(target=wait_then_hold, args=(i,)) for i in range(waiters)]
            for arrived, thread in enumerate(pool, 1):
                thread.start()
                _wait_for_tickets(Path(root) / ".verifier.queue", arrived)
                time.sleep(0.01)  # spread the polls: together, an unordered lock looks ordered
            time.sleep(hold)
        for thread in pool:
            thread.join(timeout=30)
        assert not any(t.is_alive() for t in pool)
    return order, errors


@settings(max_examples=8, deadline=None)
@given(st.integers(min_value=4, max_value=5), st.floats(min_value=0.05, max_value=0.1))
def test_lock_waiters_get_the_account_in_arrival_order(waiters, hold):
    """Waiters that arrive in order, while one run holds the lock, are served in that order.

    Two rounds per example: a polling lock gets the order right by luck only rarely, so a
    failure found once is found again when Hypothesis replays it.
    """
    account_cls = _need("cairnwork.verifier_account", "VerifierAccount")
    for _ in range(2):
        order, errors = _one_round(account_cls, waiters, hold)
        assert not errors, errors
        assert order == list(range(waiters)), order

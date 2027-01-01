"""F04 (lock waits): a held verifier-account lock turns into a bounded refusal, never a hang.

Covers the verifier-account lock commits 910c53a406 (acquisition times out instead of hanging),
c59e6251da (bad timeouts rejected, the last sleep clamped to the time left). Only the public
``VerifierAccount.exclusive`` is used; a competing holder is a second open file description on
the same lock file, so no real account, sudo or second process is needed.

Parent mode: a parent whose ``exclusive`` has no ``timeout`` parameter waits forever on a held
lock, so the hang property calls it without one in a daemon thread and fails (an assertion) if
that thread has not finished within a short wall-clock bound.
"""

from __future__ import annotations

import fcntl
import importlib
import inspect
import math
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st


def _account_module() -> Any:
    try:
        return importlib.import_module("cairnwork.verifier_account")
    except ModuleNotFoundError as exc:
        if exc.name == "cairnwork.verifier_account" and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("parent commit does not contain cairnwork.verifier_account")
        raise


def _takes_timeout(account: Any) -> bool:
    return "timeout" in inspect.signature(account.exclusive).parameters


class _Held:
    """Hold the account lock through an independent file description until closed."""

    def __init__(self, root: Path) -> None:
        self.fd = os.open(root / ".verifier.lock", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(self.fd, fcntl.LOCK_EX)

    def release(self) -> None:
        os.close(self.fd)


# No shrinking: each shrink step on a hanging parent costs a full wall-clock bound.
@settings(
    max_examples=25,
    deadline=None,
    phases=(Phase.explicit, Phase.reuse, Phase.generate),
)
@given(st.floats(min_value=0.0, max_value=0.2))
def test_a_held_lock_is_refused_in_bounded_time_not_waited_on_forever(wait: float) -> None:
    module = _account_module()
    with tempfile.TemporaryDirectory(prefix="f04-lock-") as tmp:
        root = Path(tmp)
        account = module.VerifierAccount(root=root)
        held = _Held(root)
        outcome: list[str] = []

        def attempt() -> None:
            try:
                if _takes_timeout(account):
                    manager = account.exclusive(timeout=wait)
                else:
                    manager = account.exclusive()
                with manager:
                    outcome.append("entered")
            except module.VerifierAccountError as exc:
                outcome.append(str(exc))

        waiter = threading.Thread(target=attempt, daemon=True)
        try:
            waiter.start()
            waiter.join(2.0)
            assert not waiter.is_alive(), "exclusive() kept waiting on a held lock (hang)"
            assert len(outcome) == 1 and "RESOURCE_LEASE_TIMEOUT" in outcome[0], outcome
        finally:
            held.release()
            waiter.join(2.0)


def _skip_only_in_parent(why: str) -> None:
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(why)
    pytest.fail("lock timeout parameter is missing on main: " + why)


@settings(max_examples=25, deadline=None)
@given(st.sampled_from([math.nan, math.inf, -math.inf, -1.0, -0.001, -1e9]))
def test_an_unusable_lock_timeout_is_rejected_before_entering(bad: float) -> None:
    module = _account_module()
    with tempfile.TemporaryDirectory(prefix="f04-lock-") as tmp:
        account = module.VerifierAccount(root=Path(tmp))
        if not _takes_timeout(account):
            _skip_only_in_parent("parent commit has no lock timeout to validate")
        with pytest.raises(ValueError):
            with account.exclusive(timeout=bad):
                pytest.fail("a timeout that is not a finite number >= 0 must not enter")


@settings(max_examples=25, deadline=None)
@given(st.floats(min_value=0.02, max_value=0.04))
def test_the_last_poll_sleep_never_overshoots_the_time_left(wait: float) -> None:
    module = _account_module()
    with tempfile.TemporaryDirectory(prefix="f04-lock-") as tmp:
        root = Path(tmp)
        account = module.VerifierAccount(root=root)
        if not _takes_timeout(account):
            _skip_only_in_parent("parent commit has no lock timeout")
        held = _Held(root)
        sleeps: list[float] = []
        real_sleep = time.sleep

        def recording_sleep(seconds: float) -> None:
            sleeps.append(seconds)
            real_sleep(min(seconds, 0.001))

        try:
            time.sleep = recording_sleep  # type: ignore[assignment]
            try:
                with pytest.raises(module.VerifierAccountError):
                    with account.exclusive(timeout=wait):
                        pytest.fail("lock is held elsewhere")
            finally:
                time.sleep = real_sleep  # type: ignore[assignment]
        finally:
            held.release()
        assert all(seconds <= wait + 1e-9 for seconds in sleeps), (wait, sleeps)

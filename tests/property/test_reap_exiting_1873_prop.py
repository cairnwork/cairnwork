"""#1873 (Refs #1849) as a property: what the collector leaves in its process group as it exits,
and which goes within the wait's cap, is not an escape. reap() counts exactly the processes that
stay: those outside the group and those of the group still there when the capped wait ends. Fake
process table and clock: no real process is listed or signalled."""

from __future__ import annotations

import importlib
import inspect
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import verifier_account
from cairnwork.verifier_account import VerifierAccount

# GROUP: the collector's group id (sudo, not in the account's ps); the collector has exited
GROUP = 100
CAP = 2.0
# how long each leftover of the collector's group takes to go, well inside the cap
EXITING = st.lists(st.floats(0.01, 1.8), max_size=5)


def _optional(name):
    try:
        return importlib.import_module(f"cairnwork.{name}")
    except ImportError:  # absent: the behaviour below is still asserted
        return None


@given(EXITING, st.integers(0, 3), st.integers(0, 3))
@example([0.05], 0, 0)  # the collector's resource tracker, a moment behind it
@example([0.3, 0.3], 1, 1)  # what stays is still counted, in the group or out of it
def test_only_what_stays_is_counted_as_escaped(exiting, stuck, outside):
    now = 0.0
    group_ends = [*exiting, *[float("inf")] * stuck]

    def table():
        rows = [(2000 + n, 1, GROUP, "R") for n, end in enumerate(group_ends) if now < end]
        return rows + [(3000 + n, 1, 3000 + n, "R") for n in range(outside)]

    def sleep(seconds):
        nonlocal now
        now += seconds

    with pytest.MonkeyPatch.context() as patch:
        linux = SimpleNamespace(platform="linux")  # no exempt daemons: every pid counts
        patch.setattr(verifier_account, "sys", linux)
        if seen := _optional("verifier_seen"):
            patch.setattr(seen, "sys", linux, raising=False)
        if ns := _optional("proc_ns"):
            patch.setattr(ns, "sandbox_members", lambda group: set())
        if waiting := _optional("verifier_group"):
            patch.setattr(waiting, "sys", linux)
            patch.setattr(waiting, "_rows", lambda user, timeout: table())
            patch.setattr(waiting, "_now", lambda: now)
            patch.setattr(waiting, "_sleep", sleep)

        def listed(self, deadline, attempts):
            return [(p, pp) for p, pp, _g, _s in table()]

        patch.setattr(VerifierAccount, "_list", listed)
        patch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})
        patch.setattr(VerifierAccount, "_kill_until_clean", lambda self, attempts, deadline: 0)
        account = VerifierAccount(user="x", root=Path("/nonexistent"))
        named = "group" in inspect.signature(account.reap).parameters
        got = int(account.reap(**({"group": GROUP} if named else {})))

    drawn = f"exiting={exiting} stuck={stuck} outside={outside}"
    assert got == stuck + outside, f"{drawn}: {got} counted, {stuck + outside} stayed"
    assert now <= CAP + 1e-9, f"{drawn}: waited {now:.2f}s, past the cap"

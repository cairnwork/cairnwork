"""#2236 as a property: the count taken before the account's kill leaves out the run's own sandbox
(its namespace init and whatever is below it) and nothing else, while the listing taken after that
kill leaves out nothing. Fake process table and /proc: no real process is listed or signalled."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import proc_ns, verifier_account, verifier_escape, verifier_group, verifier_seen
from cairnwork.verifier_account import VerifierAccount

# LEADER: the run's group id (sudo, not in the account's ps); MONITOR: its child, the run's own
# process; INIT: the sandbox's namespace init, in a session of its own
LEADER, MONITOR, INIT = 100, 101, 102

# one process below the init each: (which earlier one is its parent, whether it is a nested init)
BELOW = st.lists(st.tuples(st.integers(0, 7), st.booleans()), max_size=5)


@given(BELOW, st.integers(0, 3), st.booleans())
@example([(0, False), (1, False)], 0, False)  # an honest run stopped early: nothing escaped
@example([(0, True)], 2, False)  # processes outside the sandbox are still counted
@example([(0, False)], 0, True)  # a member that outlives the kill is not clean
def test_only_the_runs_sandbox_is_left_out_and_only_before_the_kill(below, outside, alive):
    tree = {MONITOR: (LEADER, False), INIT: (MONITOR, True)}
    for n, (choice, nested) in enumerate(below):
        tree[INIT + 1 + n] = (INIT + choice % (n + 1), nested)
    rows = [(MONITOR, LEADER, LEADER, "S")]
    rows += [(pid, tree[pid][0], INIT, "R") for pid in tree if pid != MONITOR]
    rows += [(900 + n, 1, 900 + n, "S") for n in range(outside)]
    after = [(INIT, 1)] if alive else []
    now = 0.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    with pytest.MonkeyPatch.context() as patch:
        linux = SimpleNamespace(platform="linux")  # no exempt daemons: every pid counts
        for module in (verifier_account, verifier_group, verifier_seen):
            patch.setattr(module, "sys", linux)
        patch.setattr(proc_ns, "os", SimpleNamespace(listdir=lambda path: [str(p) for p in tree]))
        patch.setattr(proc_ns, "_parent_and_init", lambda path: tree[int(path.split("/")[-2])])
        patch.setattr(verifier_group, "_rows", lambda user, timeout: list(rows))
        patch.setattr(verifier_group, "_now", lambda: now)
        patch.setattr(verifier_group, "_sleep", sleep)
        patch.setattr(verifier_escape, "kill_target_ok", lambda user: True)
        patch.setattr(verifier_seen, "before_kill", lambda user, count, deadline: (None, deadline))
        patch.setattr(VerifierAccount, "_list", lambda self, deadline, attempts: after)
        patch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})
        ran = SimpleNamespace(returncode=0)  # the kill ran
        kill = SimpleNamespace(run=lambda *a, **k: ran, SubprocessError=OSError,
                               TimeoutExpired=TimeoutError)  # fmt: skip
        patch.setattr(verifier_account, "subprocess", kill)  # no real kill
        account = VerifierAccount(user="x", root=Path("/nonexistent"))
        got = int(account.reap(1, group=LEADER))  # 1: the monitor is the run's own

    drawn = f"tree={tree} outside={outside} alive={alive}"
    if alive:  # the kill left one behind: never clean (``main`` then stays in the count)
        assert got > outside, f"{drawn}: {got} counted, a member outlived the kill"
    else:
        assert got == outside, f"{drawn}: {got} counted as escaped, {outside} are outside"

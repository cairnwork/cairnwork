"""#1862 (Refs #1849) as a property: the hook watchdog signals a process group only when it was
asked to and it leads that group, and then names that group by its number, never 0 ("whatever
group I am in", which can be the runner's). Fake os, ps and clock inside hook_watch: no real
process is listed or signalled."""

from __future__ import annotations

import signal
import subprocess
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import hook_watch

PIDS = st.integers(2, 10_000)
# the group the watchdog is in: its own (it leads it) or another one
GROUPS = st.one_of(st.none(), st.integers(0, 10_000))


@given(PIDS, GROUPS, st.booleans(), st.integers(0, 3))
@example(500, 100, True, 0)  # the bug: not the leader, the runner's group was killed
@example(500, None, True, 1)  # the leader still ends its own group, after the session
@example(500, None, False, 0)  # a normal hook exit keeps the hook's status
def test_only_the_leader_signals_its_group(me, group, kill_group, members):
    group = me if group is None else group
    alive = {me + n for n in range(1, members + 1)}
    sent: list[tuple[str, int, int]] = []

    def ps(argv, **_kwargs):
        rows = "".join(f"{pid} S\n" for pid in [me, *sorted(alive)])
        return subprocess.CompletedProcess(argv, 0, rows, "")

    def kill(pid, sig):
        sent.append(("kill", pid, sig))
        alive.discard(pid)

    fake_os = SimpleNamespace(
        getpid=lambda: me,
        getpgrp=lambda: group,
        getsid=lambda pid: me,
        kill=kill,
        killpg=lambda pgid, sig: sent.append(("killpg", pgid, sig)),
    )
    fake_ps = SimpleNamespace(run=ps, TimeoutExpired=subprocess.TimeoutExpired)
    clock = SimpleNamespace(monotonic=lambda: 0.0, sleep=lambda seconds: None)
    with (
        mock.patch.object(hook_watch, "os", fake_os),
        mock.patch.object(hook_watch, "subprocess", fake_ps),
        mock.patch.object(hook_watch, "time", clock),
    ):
        hook_watch._kill_session(kill_group=kill_group)

    want = [("kill", me + n, signal.SIGKILL) for n in range(1, members + 1)]
    if kill_group and group == me:
        want.append(("killpg", me, signal.SIGKILL))
    assert sent == want, f"me={me} group={group} kill_group={kill_group}: sent {sent}"

"""#2231 as a property: a run that is stopped is counted only after its sandbox has ended. The
namespace init is found while it is still below the run's leader (the kill orphans it) and waited
for after the kill; a process outside the sandbox is not waited for and is still counted, and so is
a sandbox that outlasts the wait. Fake /proc, pidfd and process: nothing real is started."""

from __future__ import annotations

import builtins
import io
import os
import select
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import confined, survivor_argv

LEADER, INIT = 100, 101  # the run's group leader (bwrap's monitor) and its namespace init

# one process below the init each: (which earlier one is its parent, whether it is a nested init)
BELOW = st.lists(st.tuples(st.integers(0, 7), st.booleans()), max_size=5)
# one escaped process each: whether it is still a child of the leader when the run is stopped
ESCAPED = st.lists(st.booleans(), max_size=3)


def _fake_world(patch, parents, inits, sandbox, alive, hung):
    """Put the fake /proc, pidfd, poll and process in place of the real ones."""
    held: dict[int, int] = {}  # fake pidfd (a real descriptor, so closing it works) -> pid

    def kill_group(group):
        alive.discard(LEADER)
        for pid, parent in parents.items():
            if parent == LEADER:
                parents[pid] = 1  # orphaned: no longer the leader's descendant
        return True

    def pidfd_open(pid, flags=0):
        fd = os.open(os.devnull, os.O_RDONLY)
        held[fd] = pid
        return fd

    class Poll:
        def register(self, fd, events=0):
            self.pid = held[fd]

        def poll(self, milliseconds=None):
            if LEADER in alive or (hung and self.pid in sandbox):
                return []
            ended = {self.pid}
            for pid in sorted(parents):  # a parent's pid is below its child's inside the sandbox
                if parents[pid] in ended:
                    ended.add(pid)
            alive.difference_update(ended)
            return [(0, 1)]

    real_open, real_listdir = builtins.open, os.listdir

    def fake_open(file, *args, **kwargs):
        parts = str(file).split("/")  # "", "proc", pid, "status"
        if parts[:2] != ["", "proc"] or not parts[2].isdigit():
            return real_open(file, *args, **kwargs)
        pid = int(parts[2])
        nspid = f"{pid}\t1" if pid in inits else str(pid)
        return io.BytesIO(f"Name:\tx\nPPid:\t{parents[pid]}\nNSpid:\t{nspid}\n".encode())

    def fake_listdir(path="."):
        return [str(p) for p in alive] if str(path) == "/proc" else real_listdir(path)

    process = SimpleNamespace(pid=LEADER, stdout=None, returncode=-9, wait=lambda timeout=None: -9)
    fake_subprocess = SimpleNamespace(
        Popen=lambda *a, **k: process,
        PIPE=subprocess.PIPE,
        STDOUT=subprocess.STDOUT,
        DEVNULL=subprocess.DEVNULL,
        TimeoutExpired=subprocess.TimeoutExpired,
    )

    patch.setattr(confined, "subprocess", fake_subprocess)
    patch.setattr(confined, "copy_capped", lambda source, log: None)
    patch.setattr(confined, "_wait_unreaped", lambda pid, timeout, stop=None: True)
    patch.setattr(confined, "_running", lambda pid: True)  # stopped early
    patch.setattr(confined, "_kill_group", kill_group)
    patch.setattr(confined, "end_group", lambda group: True)
    patch.setattr(
        confined,
        "_sweep_survivors",  # every process of the run that has not ended when it looks
        lambda *a, **k: survivor_argv.Survivors(len(alive - {LEADER}), ()),
    )
    patch.setattr(os, "pidfd_open", pidfd_open, raising=False)
    patch.setattr(select, "poll", Poll, raising=False)
    patch.setattr(select, "POLLIN", 1, raising=False)
    patch.setattr(os, "listdir", fake_listdir)
    patch.setattr(builtins, "open", fake_open)


@given(BELOW, ESCAPED, st.booleans())
@example([(0, False)], [], False)  # an honest run stopped early: nothing is left to count
@example([(0, True), (1, False)], [True, False], False)  # escaped processes are still counted
@example([(0, False)], [True], True)  # a sandbox that outlasts the wait is counted
def test_the_count_starts_after_the_stopped_runs_sandbox_has_ended(below, escaped, hung):
    parents = {LEADER: 1, INIT: LEADER}
    inits = {INIT}
    for n, (choice, nested) in enumerate(below):
        pid = INIT + 1 + n
        parents[pid] = INIT + choice % (n + 1)
        if nested:
            inits.add(pid)
    sandbox = set(parents) - {LEADER}
    outside = {900 + n for n in range(len(escaped))}
    parents.update({900 + n: LEADER if child else 1 for n, child in enumerate(escaped)})
    alive = set(parents)
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        _fake_world(patch, parents, inits, sandbox, alive, hung)
        env = {confined.RUN_TOKEN_VAR: "0" * 32}
        log = Path(tmp) / "log"
        _, timed_out, survivors = confined.execute(["x"], None, env, 60, log, stop=lambda: True)

    got, expected = int(survivors), len(outside) + (len(sandbox) if hung else 0)
    assert not timed_out
    assert got == expected, (
        f"sandbox={len(sandbox)} escaped={len(outside)} hung={hung}: {got} counted, {expected} left"
    )

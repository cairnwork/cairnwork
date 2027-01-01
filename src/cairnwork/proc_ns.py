"""Wait for a killed run's sandbox to be gone before its processes are counted (Linux).

bwrap's pid-namespace init and the command under it are in their own session, not in the run's
process group: they die only after the monitor does (--die-with-parent), so the run's leader being
reaped does not mean they ended, and the sweep can still list them as escaped. A pid namespace's
init exits only after every other process in it has, so waiting for it covers them all. The
sweep runs unchanged after the wait, also when the wait runs out. Only the account's own count,
taken before its kill, leaves out ``sandbox_members``; the listing after that kill does not.

Only a run whose leader is still there (stopped early, or timed out) has inits to find. After a
normal end the leader is a zombie and its init has a new parent, so nothing is held or waited for.
"""

from __future__ import annotations

import os
import select
import time

WAIT_SECONDS = 10.0


def _parent_and_init(path: str) -> tuple[int, bool]:
    """(parent pid, whether it is the init of a pid namespace below ours) from a status file."""
    parent, init = 0, False
    with open(path, "rb") as handle:
        for line in handle:
            words = line.split()
            if words[:1] == [b"PPid:"]:
                parent = int(words[1])
            elif words[:1] == [b"NSpid:"]:
                init = len(words) > 2 and words[-1] == b"1"
    return parent, init


def _tree(proc: str) -> tuple[dict[int, list[int]], set[int]]:
    """(children by parent pid, the pid-namespace inits); empty when /proc cannot be read."""
    children: dict[int, list[int]] = {}
    inits: set[int] = set()
    try:
        names = [name for name in os.listdir(proc) if name.isdigit()]
    except OSError:
        return children, inits
    for name in names:
        try:
            parent, init = _parent_and_init(f"{proc}/{name}/status")
        except (OSError, ValueError, IndexError):
            continue
        children.setdefault(parent, []).append(int(name))
        if init:
            inits.add(int(name))
    return children, inits


def _below(children: dict[int, list[int]], root: int) -> list[int]:
    found, pending = [], [root]
    while pending:
        for child in children.pop(pending.pop(), []):
            pending.append(child)
            found.append(child)
    return found


def namespace_inits(root: int, proc: str = "/proc") -> list[int]:
    """The pid-namespace inits among the descendants of ``root``; [] when /proc cannot be read."""
    children, inits = _tree(proc)
    return [pid for pid in _below(children, root) if pid in inits]


def sandbox_members(root: int, proc: str = "/proc") -> set[int]:
    """The namespace init under ``root`` and every process below it: what ends with the run's own
    sandbox. A process that left the sandbox is not below its init, so it is never here. A run has
    one sandbox: with a second init beside it, none can be told to be the run's, so none is here."""
    children, inits = _tree(proc)
    below = {p: _below(dict(children), p) for p in _below(dict(children), root) if p in inits}
    nested = {p for pids in below.values() for p in pids}
    tops = [p for p in below if p not in nested]
    return {tops[0], *below[tops[0]]} if len(tops) == 1 else set()


def hold_inits(root: int) -> list[int]:
    """A pidfd for each namespace init under ``root``. Call before the run's group is killed:
    afterwards they are no longer its descendants. [] off Linux."""
    pidfd_open = getattr(os, "pidfd_open", None)
    if pidfd_open is None:
        return []
    held = []
    for pid in namespace_inits(root):
        try:
            held.append(pidfd_open(pid))
        except OSError:
            continue  # gone
    return held


def await_exit(held: list[int], seconds: float = WAIT_SECONDS) -> None:
    """Wait (bounded) for each held process to exit, then close the descriptors."""
    deadline = time.monotonic() + seconds
    try:
        for fd in held:
            poller = select.poll()
            poller.register(fd, select.POLLIN)
            poller.poll(max(0.0, deadline - time.monotonic()) * 1000)
    finally:
        for fd in held:
            os.close(fd)

"""One guarded ``killpg`` for every place that ends a child's process group (#1849).

``os.killpg(0)`` is our own group and ``killpg(1)`` / a negative id reaches far past a child; a
group id that is ours ends the caller itself (and, from a shell, its session). None of those is
ever a child's group, so none is sent. A real child started with ``start_new_session=True`` has a
group id equal to its pid and is not ours: it is signalled as before, and the errors
(``ProcessLookupError``, ``PermissionError``) still reach the caller to handle as it did.
"""

from __future__ import annotations

import os
import signal
import sys
import time
from pathlib import Path

END_SECONDS, END_WAIT = 5.0, 0.002  # how long ``end_group`` tries, and its pause


def group_ok(pgid: int) -> bool:
    """Whether ``pgid`` can be some other process's group: above 1 and not this process's own."""
    return pgid > 1 and pgid != os.getpgrp()


def safe_killpg(pgid: int, sig: int) -> bool:
    """``os.killpg(pgid, sig)`` unless ``group_ok`` says no; whether a signal was sent."""
    if not group_ok(pgid):
        return False
    os.killpg(pgid, sig)
    return True


def end_group(pgid: int) -> bool:
    """SIGKILL the group until nothing is left in it; whether it is known gone.

    One ``killpg`` can miss a member that is being forked (macOS), so its success does not mean
    the group ended. Call this once the leader is reaped: any member left keeps the id in use, and
    a reaped, empty group is ``ProcessLookupError`` at once. ``PermissionError`` is a member that
    is exiting or is not ours: asked again, and not known gone if it stays. On Linux dead members
    that nobody reaps (a container whose first process does not) are gone too."""
    if not group_ok(pgid):
        return False
    deadline = time.monotonic() + END_SECONDS
    while True:
        try:
            os.killpg(pgid, signal.SIGKILL)
            if sys.platform.startswith("linux") and _only_dead(pgid):
                return True
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(END_WAIT)


def _only_dead(pgid: int) -> bool:
    """Linux: the group has members in /proc and each one is dead, only not reaped yet."""
    states = []
    for stat in Path("/proc").glob("[0-9]*/stat"):
        try:
            state, _parent, group = stat.read_text(errors="replace").rpartition(")")[2].split()[:3]
        except (OSError, ValueError):  # exited while we looked
            continue
        if int(group) == pgid:
            states.append(state)
    return bool(states) and set(states) <= {"Z", "X"}

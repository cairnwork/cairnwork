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
    """macOS: SIGKILL the group until nothing is left in it; whether it is known gone. Elsewhere
    the caller's one ``killpg`` is enough, and this sends nothing.

    One ``killpg`` can miss a member that is being forked there, so its success does not mean the
    group ended. Call this once the leader is reaped: any member left keeps the id in use, and
    a reaped, empty group is ``ProcessLookupError`` at once. ``PermissionError`` is a member that
    is exiting or is not ours: asked again, and not known gone if it stays."""
    if not group_ok(pgid):
        return False
    if sys.platform != "darwin":
        return True  # Linux refuses a fork while a signal is pending: none is missed
    deadline = time.monotonic() + END_SECONDS
    while True:
        try:
            os.killpg(pgid, signal.SIGKILL)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        if time.monotonic() >= deadline:
            return False
        time.sleep(END_WAIT)

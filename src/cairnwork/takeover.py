"""Supersede a FAILED task without letting two attempts overlap (#244 window 1).

A FAILED task whose attempt's processes are not shown gone carries a mark in the ledger
(unswept.py); superseding it and submitting its card again would start a second attempt beside
them. So the takeover runs the sweep recovery uses (``confined.sweep_marked`` on the attempt's
``CAIRNWORK_ATTEMPT`` tag, and the worker account the attempt ran as) and looks again until the
processes are shown gone (``confined.confirm_gone``): the whole table read, no marked process
listed, none of the owner's processes hiding its environment, the run root readable, and the
worker account idle (its processes cannot be inspected, so any one of them keeps the fence).
Only then does it supersede, dropping the mark in the same ledger transaction. Otherwise it
refuses (``TakeoverRefused``, exit 2 of route) with the reason's code (``Sweep.problem``) and
records the reason, shown by ``status``. There is no override: fail closed, run it again. A task
without a mark supersedes exactly as before.

``run_root``: the state's run root. An owner process whose environment macOS withholds carries no
readable tag, so the sweep also ties one to the attempt by a working directory inside
``<run_root>/<attempt_id>``, as the worker's own sweep does (#537). The clone may be removed by
then, so its path is named, not listed. The attempt's other run directories still there (verifier
checkouts, private run dirs: proc_cwd.attempt_dirs) are listed too: recovery keeps them, emptied
of files, while the processes are not shown gone, and they are removed here once the takeover is
done. Only a process that began after the attempt's DISPATCHED entry is touched. Without
``run_root`` or that entry only marked ones are found.

A refusal names what keeps the fence (``Sweep.kept_by``: pids with a fixed label each, never
text a process supplies), so the operator can stop those processes or wait for them, then run
the takeover again.

The account an attempt ran as is in its mark. A mark made from a journal entry from before #244
names UNKNOWN_ACCOUNT (unswept.py): ``account`` (the state's configured worker account) is then
assumed; with none configured the takeover is refused until an operator sets it.

A LEGACY mark (made at the ledger migration; the attempt is unknown to the ledger) needs the
journal: every attempt it names for the task is swept, each with the account its WORKER_STARTED
entry names (UNKNOWN_ACCOUNT: as above). The processes carry the attempt id only, never the
task id, so a task the journal names no attempt for cannot be swept at all (the journal may be
missing, recreated or restored): refused (LEGACY_ATTEMPT_UNKNOWN), for a maintainer by hand.
"""

from __future__ import annotations

import os
from contextlib import suppress
from pathlib import Path
from typing import NoReturn

from cairnwork import unswept
from cairnwork.confined import ATTEMPT_ENV, Sweep, confirm_gone, sweep_marked
from cairnwork.journal import Journal, dispatch_mark, dispatch_time
from cairnwork.ownership import (
    TRANSITIONS,
    InvalidStatusTransition,
    OwnershipLedger,
    OwnershipRecord,
    TakeoverRefused,
)
from cairnwork.proc_cwd import attempt_dirs
from cairnwork.recovery import ROOT_UNSEEN, _leftover_names, _log_leftovers, _remove_leftovers
from cairnwork.verify_cleanup import _searchable
from cairnwork.workspace import ATTEMPT_ID


def supersede(
    ledger: OwnershipLedger,
    task_id: str,
    *,
    journal: Journal | None = None,
    account: str | None = None,
    run_root: Path | None = None,
    leftovers_log: Path | None = None,
    left: list[str] | None = None,
) -> OwnershipRecord:
    """Mark the task SUPERSEDED. Raises TakeoverRefused while its attempt's processes are not
    shown gone; InvalidStatusTransition as ``ledger.set_status`` does. ``account``: the state's
    configured worker account, assumed where the attempt's own is unknown. Directories that could
    not be removed do not undo the takeover: their names are added to ``left`` and, when
    ``leftovers_log`` is given, to that file (as recovery does)."""
    held = ledger.unswept_attempt(task_id)
    if held is None:
        return ledger.set_status(task_id, "SUPERSEDED")
    current = ledger.get(task_id=task_id)
    if "SUPERSEDED" not in TRANSITIONS.get(current.status, frozenset()):
        raise InvalidStatusTransition(f"{current.status} -> SUPERSEDED")
    entries = journal.entries(task_id) if journal is not None else []
    if held.attempt_id != unswept.LEGACY:
        attempts = [(held.attempt_id, held.account)]
    else:
        attempts = _legacy_attempts(ledger, task_id, entries)
    missed: list = []  # the run root, when a listing for the scope below could not read it
    unseen = run_root is not None and _searchable(Path(run_root)) is False
    for attempt_id, ran_as in attempts:
        if ran_as == unswept.UNKNOWN_ACCOUNT and not account:
            why = f"the account attempt {attempt_id} ran as is unknown (journaled before #244)"
            _refuse(ledger, task_id, f"SWEEP_UNAVAILABLE: {why} and agy_run_as_user is not set")
        own = [e for e in entries if e.attempt_id == attempt_id]
        scope = _clone_scope(run_root, attempt_id, dispatch_time(own), missed)
        ran_as = account if ran_as == unswept.UNKNOWN_ACCOUNT else ran_as
        found = _swept(attempt_id, ran_as, dispatch_mark(own), **scope)
        if not found.gone:
            kept = found.kept_by()
            keeping = f"; kept by: {kept}" if kept else ""
            _refuse(ledger, task_id, f"{found.problem()} (attempt {attempt_id}){keeping}")
    # not seeing the directories is not having none; the marked processes were swept above
    if unseen or missed:
        _refuse(ledger, task_id, ROOT_UNSEEN)
    record = ledger.set_status(task_id, "SUPERSEDED", swept=held.attempt_id)
    if run_root is not None:  # no later sweep needs the directories
        for attempt_id, _ran_as in attempts:
            _remove_leftovers(run_root, attempt_id)
            stayed = _leftover_names(run_root, attempt_id)
            if stayed and left is not None:
                left += stayed
            if stayed and leftovers_log is not None:
                with suppress(OSError):  # ``left`` still names them
                    _log_leftovers(leftovers_log, task_id, attempt_id, stayed)
    return record


def _legacy_attempts(ledger: OwnershipLedger, task_id: str, entries) -> list[tuple[str, str]]:
    """(attempt id, account it ran as) of every attempt the journal names for the task."""
    attempts = sorted({e.attempt_id for e in entries if e.attempt_id})  # "" marks nothing
    if not attempts:
        why = "its processes carry no task id, so none can be swept (a maintainer checks by hand)"
        _refuse(ledger, task_id, f"LEGACY_ATTEMPT_UNKNOWN: no journaled attempt; {why}")
    return [
        (a, unswept.journaled_account([e for e in entries if e.attempt_id == a]) or "")
        for a in attempts
    ]


def _clone_scope(
    run_root: Path | None, attempt_id: str, since: float | None, missed: list | None = None
) -> dict:
    """sweep_marked's cwd arguments for the attempt's clone and its other run directories; none
    for an id that is not a run's (a journal is a file). The clone's leaf is not resolved: a link
    left there cannot move it (#578); the others are real directories only (``missed``: as for
    attempt_dirs)."""
    if run_root is None or not ATTEMPT_ID.fullmatch(attempt_id):
        return {}
    root = os.path.realpath(run_root)
    clone = os.path.join(root, attempt_id)
    others = [str(d) for d in attempt_dirs([root], attempt_id, missed) if str(d) != clone]
    return {"cwd_dirs": (clone, *others), "cwd_roots": (root,), "cwd_since": since}


def _swept(attempt_id: str, account: str | None, mark: str, **cwd) -> Sweep:
    def look() -> Sweep:  # mark: the attempt's DISPATCHED boot mark (journal), "" if unknown
        who = account or None
        return sweep_marked(ATTEMPT_ENV, attempt_id, account=who, dispatched=mark, **cwd)

    return confirm_gone(look(), look)


def _refuse(ledger: OwnershipLedger, task_id: str, why: str) -> NoReturn:
    ledger.note_refusal(task_id, why)
    raise TakeoverRefused(f"{task_id}: {why}; the card stays held, retry after they are gone")

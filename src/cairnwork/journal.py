"""Append-only attempt journal: what a run was about to do, written before it does it.

Recovery (recovery.py) reads the last phase of each attempt to decide what a crash
left behind. Rows are never updated or deleted (triggers), so a crash can only
lose the step it was in, never rewrite history.

TEST_SOURCE stays a journal phase (Issue #175): recovery treats it like any phase between
CANDIDATE and VERIFYING (a crash right after it settles FAILED, INTERRUPTED_AFTER_TEST_SOURCE;
no Core verdict can exist yet), and cairnwork_attest reads it. Opening a journal that predates it
migrates the table, the append-only triggers and the indexes inside one transaction.

A FAILED FINISHED row may carry ``uncomparable``, the code of an attempt that ended with no
evidence (#234: the base, its environment or the verifier account could not be judged; #673:
the per-attempt gate could not read GitHub, TRUST_UNREAD). The owner
process writes it in the 0700 state, so the Issue comment reads it from here, never from the
runner log or the current config. An isolated worker (another uid) cannot write here; a same-uid
worker is no boundary for this file, as for the ledger and the notary, so for it the claim is
only as strong as the FAILED/COMPLETED wording already read from here (no_evidence refuses rows
merely appended). It is an added column (default ""): older code still reads and writes the
journal, and older rows read as "".
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from cairnwork import proc_start

# The per-attempt gate's code when GitHub could not be read: no evidence, not a trust change (#673)
TRUST_UNREAD = "TRUST_CHECK_FAILED_BEFORE_ATTEMPT"
PHASES = (
    "DISPATCHED",  # attempt id chosen, ledger moved to DISPATCHED (boot = boot mark, #244)
    "WORKER_STARTED",  # clone created, worker about to run (detail = worker account or "")
    "CANDIDATE",  # candidate commit created and checked (detail = commit id)
    "TEST_SOURCE",  # hidden-test mode this run used (detail = bundle | auto); read by attest
    "VERIFYING",  # verifiers about to run on the candidate
    "NOTARIZING",  # Core about to be called
    # FINISHED: the run's last row, journaled before its ledger move (pipeline.py). detail =
    # COMPLETED or FAILED (the run's own decision), or the ledger's status (e.g. CANCELLED) when the
    # run lost a race and never started. If the ledger move then fails, the error propagates and the
    # task stays in flight with FINISHED journaled. Recovery reads only COMPLETED/FAILED details:
    # a FAILED one stands (no Core verdict lookup); COMPLETED does not override Core's verdict.
    # A FAILED one may add ``uncomparable`` (no_evidence), never another detail.
    "FINISHED",
)

_TABLE = """
CREATE TABLE IF NOT EXISTS attempt_journal (
    seq        INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id    TEXT NOT NULL,
    attempt_id TEXT NOT NULL,
    phase      TEXT NOT NULL CHECK (phase IN
        ('DISPATCHED', 'WORKER_STARTED', 'CANDIDATE', 'TEST_SOURCE', 'VERIFYING', 'NOTARIZING',
         'FINISHED')),
    detail     TEXT NOT NULL DEFAULT '',
    at         TEXT NOT NULL,
    boot       TEXT NOT NULL DEFAULT '',
    uncomparable TEXT NOT NULL DEFAULT ''
)
"""

_SCHEMA = (
    "CREATE INDEX IF NOT EXISTS attempt_journal_task ON attempt_journal (task_id)",
    """CREATE TRIGGER IF NOT EXISTS attempt_journal_no_update BEFORE UPDATE ON attempt_journal
    BEGIN SELECT RAISE(ABORT, 'attempt_journal is append-only'); END""",
    """CREATE TRIGGER IF NOT EXISTS attempt_journal_no_delete BEFORE DELETE ON attempt_journal
    BEGIN SELECT RAISE(ABORT, 'attempt_journal is append-only'); END""",
)

_ONE_DISPATCH = (
    "CREATE UNIQUE INDEX IF NOT EXISTS attempt_journal_one_dispatch"
    " ON attempt_journal (task_id) WHERE phase = 'DISPATCHED'"
)


class JournalIntegrityViolation(Exception):
    """The journal already has two DISPATCHED rows for one task; reconcile it by hand."""

    code = "JOURNAL_INTEGRITY_VIOLATION"


class AlreadyDispatched(Exception):
    """A DISPATCHED row already exists for this task: only one attempt may start."""


@dataclass(frozen=True)
class Entry:
    task_id: str
    attempt_id: str
    phase: str
    detail: str
    boot: str = ""  # DISPATCHED only: proc_start.boot_mark() when it was written (#244)
    uncomparable: str = ""  # FINISHED FAILED only: the no-evidence code (#234)
    at: str = ""  # when it was written (UTC, ISO 8601)


def dispatch_mark(entries: list[Entry]) -> str:
    """The boot mark of the attempt's DISPATCHED entry: none of its processes started before.
    "" if there is none (no entry, macOS, a journal from before the mark): the strict rule."""
    return next((e.boot or "" for e in entries if e.phase == "DISPATCHED"), "")


def dispatch_time(entries: list[Entry]) -> float | None:
    """When the attempt's DISPATCHED entry was written (epoch seconds): its processes started
    later. None if there is none or it does not read as a time."""
    at = next((e.at for e in entries if e.phase == "DISPATCHED"), "")
    try:
        return datetime.fromisoformat(at).timestamp()
    except ValueError:
        return None


def no_evidence(phases: list[Entry]) -> str:
    """The UNCOMPARABLE code the owner journaled when the attempt (``phases``, its rows in order)
    finished FAILED with no evidence; "" for any other ending and for rows from before #234.
    Only one owner run counts: DISPATCHED first (one per task), one FINISHED and it is the last
    row. A row appended by anyone else (the triggers refuse UPDATE and DELETE, not INSERT) adds a
    second FINISHED or an attempt without DISPATCHED, so it cannot make the claim."""
    if not phases or phases[0].phase != "DISPATCHED":
        return ""
    last = phases[-1]
    finished = sum(1 for e in phases if e.phase == "FINISHED")
    if finished != 1 or last.phase != "FINISHED" or last.detail != "FAILED":
        return ""
    return last.uncomparable or ""


class Journal:
    def __init__(self, path: Path) -> None:
        self._path = Path(path)
        conn = self._connect()
        try:
            conn.execute("BEGIN IMMEDIATE")  # migration, triggers and indexes: one write lock
            try:
                _widen_phase_check(conn)
                conn.execute(_TABLE)
                _add_columns(conn)
                for statement in _SCHEMA:
                    conn.execute(statement)
                _refuse_double_dispatch(conn)
                conn.execute(_ONE_DISPATCH)
                conn.execute("COMMIT")
            except sqlite3.IntegrityError as exc:
                raise JournalIntegrityViolation(f"{JournalIntegrityViolation.code}: {exc}") from exc
            finally:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
        finally:
            conn.close()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._path, timeout=30, isolation_level=None)
        conn.execute("PRAGMA synchronous=FULL")
        return conn

    def record(
        self, task_id: str, attempt_id: str, phase: str, detail: str = "", uncomparable: str = ""
    ) -> None:
        if phase not in PHASES:
            raise ValueError(f"unknown phase {phase!r}")
        if uncomparable and (phase, detail) != ("FINISHED", "FAILED"):
            raise ValueError("only a FAILED FINISHED row can say uncomparable")
        conn = self._connect()
        try:
            boot = proc_start.boot_mark() if phase == "DISPATCHED" else ""
            at = datetime.now(UTC).isoformat()
            conn.execute(
                "INSERT INTO attempt_journal"
                " (task_id, attempt_id, phase, detail, at, boot, uncomparable)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (task_id, attempt_id, phase, detail, at, boot, uncomparable),
            )
        except sqlite3.IntegrityError as exc:
            if phase == "DISPATCHED":
                raise AlreadyDispatched(task_id) from exc
            raise
        finally:
            conn.close()

    def entries(self, task_id: str) -> list[Entry]:
        conn = self._connect()
        try:
            rows = conn.execute(
                "SELECT task_id, attempt_id, phase, detail, boot, uncomparable, at"
                " FROM attempt_journal"
                " WHERE task_id = ? ORDER BY seq",
                (task_id,),
            ).fetchall()
        finally:
            conn.close()
        return [Entry(*row) for row in rows]


def _widen_phase_check(conn: sqlite3.Connection) -> None:
    """A journal created before TEST_SOURCE has the old CHECK: rebuild it, keeping rows.

    Runs inside the caller's BEGIN IMMEDIATE, so the check below cannot go stale; the caller then
    recreates the triggers and indexes before the same COMMIT.
    """
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'attempt_journal'"
    ).fetchone()
    if row is None or "'TEST_SOURCE'" in row[0]:
        return
    conn.execute("ALTER TABLE attempt_journal RENAME TO attempt_journal_old")
    conn.execute("DROP TRIGGER IF EXISTS attempt_journal_no_update")
    conn.execute("DROP TRIGGER IF EXISTS attempt_journal_no_delete")
    conn.execute("DROP INDEX IF EXISTS attempt_journal_task")
    conn.execute("DROP INDEX IF EXISTS attempt_journal_one_dispatch")
    conn.execute(_TABLE)
    conn.execute(
        "INSERT INTO attempt_journal (seq, task_id, attempt_id, phase, detail, at)"
        " SELECT seq, task_id, attempt_id, phase, detail, at FROM attempt_journal_old"
    )
    conn.execute("DROP TABLE attempt_journal_old")


def _add_columns(conn: sqlite3.Connection) -> None:
    """A journal from before the DISPATCHED boot mark (#244) or the no-evidence code (#234) gains
    the column; its rows keep ""."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(attempt_journal)")}
    for name in ("boot", "uncomparable"):
        if name not in columns:
            conn.execute(f"ALTER TABLE attempt_journal ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")


def _refuse_double_dispatch(conn: sqlite3.Connection) -> None:
    """Name the tasks an old journal dispatched twice, before the unique index is built."""
    rows = conn.execute(
        "SELECT task_id FROM attempt_journal WHERE phase = 'DISPATCHED'"
        " GROUP BY task_id HAVING count(*) > 1 ORDER BY task_id"
    ).fetchall()
    if rows:
        tasks = ", ".join(r[0] for r in rows)
        raise JournalIntegrityViolation(
            f"{JournalIntegrityViolation.code}: dispatched twice: {tasks}"
        )

# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""SM-010..016: the attempt journal (journal.py) against an independent model.

Model: the ordered rows of one task (``rows`` = tuples (phase, detail, uncomparable)), written from
the statements. ``explore`` enumerates every reachable row sequence of up to 3 rows over six
record actions (incl. the ones that must be refused) and replays each on the real SQLite journal.
"""

from __future__ import annotations

import sqlite3

import pytest
from test_inv_sm_models import Spec, explore, make_machine, note

from cairnwork.journal import (
    PHASES,
    Journal,
    JournalIntegrityViolation,
    no_evidence,
)

T = "t0"
CAP = 3
ACTIONS = [
    ("D", "", ""),
    ("W", "acct", ""),
    ("FF", "FAILED", ""),
    ("FC", "COMPLETED", ""),
    ("FU", "FAILED", "NO_EVIDENCE"),
    ("FCU", "COMPLETED", "X"),
    ("BAD", "", ""),
]
PHASE = {
    "D": "DISPATCHED",
    "W": "WORKER_STARTED",
    "FF": "FINISHED",
    "FC": "FINISHED",
    "FU": "FINISHED",
    "FCU": "FINISHED",
    "BAD": "NOPE",
}


def _enabled(rows, action):
    return len(rows) < CAP


def _step_model(rows, action):
    name, detail, unc = action
    if PHASE[name] not in PHASES_LITERAL:
        return "ValueError"
    if unc and (PHASE[name], detail) != ("FINISHED", "FAILED"):
        return "ValueError"
    if name == "D" and any(r[0] == "DISPATCHED" for r in rows):
        return "AlreadyDispatched"
    rows.append((PHASE[name], detail, unc))
    return "ok"


PHASES_LITERAL = (
    "DISPATCHED",
    "WORKER_STARTED",
    "CANDIDATE",
    "TEST_SOURCE",
    "VERIFYING",
    "NOTARIZING",
    "FINISHED",
)


def _step_real(journal, action):
    name, detail, unc = action
    try:
        journal.record(T, "a0", PHASE[name], detail, unc)
        return "ok"
    except Exception as exc:
        return type(exc).__name__


def _evidence_model(rows):
    if not rows or rows[0][0] != "DISPATCHED":
        return ""
    fins = [r for r in rows if r[0] == "FINISHED"]
    if len(fins) != 1 or rows[-1][0] != "FINISHED" or rows[-1][1] != "FAILED":
        return ""
    return rows[-1][2]


def _obs_model(rows):
    return tuple(rows), _evidence_model(rows)


def _obs_real(journal):
    entries = journal.entries(T)
    return (tuple((e.phase, e.detail, e.uncomparable) for e in entries), no_evidence(entries))


SPEC = Spec(
    "journal",
    list,
    lambda p: Journal(p / "j.sqlite"),
    ACTIONS,
    _enabled,
    _step_model,
    _step_real,
    _obs_model,
    _obs_real,
    lambda rows: tuple(rows),
)


@pytest.fixture(scope="module")
def explored(tmp_path_factory):
    out = explore(SPEC, tmp_path_factory.mktemp("journal"))
    note(
        "SM-000-journal",
        f"{out.states} states, {len(out.edges)} edges",
        f"<= {CAP} rows, 7 actions",
    )
    return out


def test_journal_model_matches_real_program_exhaustively(explored):
    assert explored.states > 40


def test_sm010_journal_is_append_only(explored, tmp_path):
    j = Journal(tmp_path / "j.sqlite")
    j.record(T, "a0", "DISPATCHED")
    j.record(T, "a0", "WORKER_STARTED")
    conn = sqlite3.connect(tmp_path / "j.sqlite")
    for sql in ("UPDATE attempt_journal SET detail='x'", "DELETE FROM attempt_journal"):
        with pytest.raises(sqlite3.DatabaseError, match="append-only"):
            conn.execute(sql)
    seqs = [r[0] for r in conn.execute("SELECT seq FROM attempt_journal ORDER BY seq")]
    conn.close()
    assert seqs == sorted(set(seqs))
    for e in explored.edges:  # no edge ever shortened or rewrote the rows
        assert e.obs_after[0][: len(e.obs_before[0])] == e.obs_before[0]
    note(
        "SM-010",
        f"UPDATE/DELETE aborted by trigger; seq strictly increasing; {len(explored.edges)} edges kept the prefix",
        f"{explored.states} states",
    )


def test_sm011_record_extends_the_rows_by_exactly_one(explored):
    ok = [e for e in explored.edges if e.outcome == "ok"]
    bad = [e for e in explored.edges if e.outcome != "ok"]
    assert ok and bad
    assert all(len(e.obs_after[0]) == len(e.obs_before[0]) + 1 for e in ok)
    assert all(e.obs_after == e.obs_before for e in bad)
    note(
        "SM-011",
        f"{len(ok)} accepted records each added exactly one row; {len(bad)} refused ones added none",
        f"{explored.states} states",
    )


def test_sm012_unknown_phase_is_refused_and_writes_nothing(explored):
    hits = [e for e in explored.edges if e.action[0] == "BAD"]
    assert hits and all(e.outcome == "ValueError" and e.obs_after == e.obs_before for e in hits)
    assert set(PHASES) == set(PHASES_LITERAL)
    note(
        "SM-012",
        f"{len(hits)} unknown-phase records refused, nothing written; PHASES == the 7 values",
        f"{explored.states} states",
    )


def test_sm013_one_dispatched_per_task(explored):
    hits = [
        e
        for e in explored.edges
        if e.action[0] == "D" and any(r[0] == "DISPATCHED" for r in e.before)
    ]
    assert hits and all(
        e.outcome == "AlreadyDispatched" and e.obs_after == e.obs_before for e in hits
    )
    for obs in explored.observations:
        assert sum(1 for r in obs[0] if r[0] == "DISPATCHED") <= 1
    note(
        "SM-013",
        f"{len(hits)} second DISPATCHED records raised AlreadyDispatched with no row added",
        f"{explored.states} states",
    )


def test_sm014_uncomparable_only_on_finished_failed(explored):
    hits = [e for e in explored.edges if e.action[0] == "FCU"]
    assert hits and all(e.outcome == "ValueError" and e.obs_after == e.obs_before for e in hits)
    good = [e for e in explored.edges if e.action[0] == "FU" and e.outcome == "ok"]
    assert good
    for obs in explored.observations:
        assert all(not r[2] or (r[0], r[1]) == ("FINISHED", "FAILED") for r in obs[0])
    note(
        "SM-014",
        f"{len(hits)} uncomparable on COMPLETED refused; {len(good)} on FAILED accepted",
        f"{explored.states} states",
    )


def test_sm015_no_evidence_needs_one_complete_owner_run(explored):
    claims = [o for o in explored.observations if o[1]]
    assert claims
    for rows, claim in explored.observations:
        assert claim == _evidence_model(list(rows))
        if claim:
            assert (
                rows[0][0] == "DISPATCHED" and rows[-1][0] == "FINISHED" and rows[-1][1] == "FAILED"
            )
    forged = [
        o
        for o in explored.observations
        if o[0] and o[0][0][0] != "DISPATCHED" and any(r[2] for r in o[0])
    ]
    assert all(o[1] == "" for o in forged)
    note(
        "SM-015",
        f"journal.no_evidence equals the model in all {explored.states} states; {len(claims)} claims, {len(forged)} forged-looking runs refused",
        f"<= {CAP} rows",
    )


def test_sm016_journal_with_duplicate_dispatch_is_refused_on_open(tmp_path):
    path = tmp_path / "j.sqlite"
    Journal(path)
    conn = sqlite3.connect(path)
    conn.execute("DROP INDEX attempt_journal_one_dispatch")
    for a in ("a1", "a2"):
        conn.execute(
            "INSERT INTO attempt_journal (task_id, attempt_id, phase, at) VALUES ('tx', ?, 'DISPATCHED', 'now')",
            (a,),
        )
    conn.commit()
    conn.close()
    with pytest.raises(JournalIntegrityViolation, match="tx"):
        Journal(path)
    conn = sqlite3.connect(path)
    names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
    conn.close()
    assert "attempt_journal_one_dispatch" not in names  # no silent index over bad data
    note(
        "SM-016",
        "journal with two DISPATCHED rows raises JournalIntegrityViolation naming the task; no unique index built",
        "one concrete seed",
        label="NO_CEX_FOUND",
    )


TestJournalMachine = make_machine(SPEC, steps=8, examples=15)

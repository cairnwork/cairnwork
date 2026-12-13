"""INV-B22..B30: id-list rule, state-config storage and journal migration.

Implicit rules: (a) ``core_ids`` is Core's own validator, so it must behave as a *set* rule
(order and sub-selection never matter, a repeat or a padded id always fails); (b) the Intake state
config is stored as JSON, so every default must survive the round trip and a damaged file must
read as "unreadable" (None) rather than raise; (c) opening an old journal migrates it without
losing rows, and a refused migration leaves the file exactly as it was (no half-written schema).
"""

from __future__ import annotations

import json
import random
import sqlite3
import tempfile
from pathlib import Path

import pytest
from _invb_common import pick
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.intake_config import DEFAULT_CONFIG, one_line, seconds_ok, stored_config
from cairnwork.journal import Journal, JournalIntegrityViolation
from cairnwork_protocol.ids import MAX_ID_BYTES, core_ids

_VALID_ID = st.text(alphabet="abcXYZ09_-./é", min_size=1, max_size=8)
_VALID_IDS = st.lists(_VALID_ID, min_size=1, max_size=5, unique=True)


@pick()
@given(_VALID_IDS, st.integers(0, 2**16))
def test_invb22_a_valid_id_list_stays_valid_under_reorder_and_sublist(ids, seed):
    assert core_ids(ids)
    shuffled = list(ids)
    random.Random(seed).shuffle(shuffled)
    assert core_ids(shuffled)
    assert core_ids(shuffled[: max(1, len(ids) - 1)])  # any non-empty selection is valid too


@pick()
@given(_VALID_IDS, st.data())
def test_invb23_a_repeat_padding_nul_or_empty_id_always_fails(ids, data):
    victim = data.draw(st.sampled_from(ids))
    assert not core_ids([*ids, victim])  # repeat
    for bad in ("", " " + victim, victim + " ", victim + "\n", victim[:1] + "\x00", "\t"):
        assert not core_ids([*ids, bad])
    assert not core_ids([])
    assert not core_ids(tuple(ids))  # a tuple is not the wire list
    assert not core_ids([*ids, 5])
    assert not core_ids([*ids, True])


@pick()
@given(st.integers(0, 3), st.sampled_from(["a", "é", "€", "𝄞"]))
def test_invb24_the_512_byte_limit_is_measured_in_utf8_bytes_not_characters(extra, char):
    width = len(char.encode("utf-8"))
    fits = (MAX_ID_BYTES // width) * char
    assert core_ids([fits])
    assert not core_ids([fits + char * (extra + 1) if width > 1 else fits + "a" * (extra + 1)])
    assert not core_ids(["\ud800"])  # a lone surrogate has no UTF-8 form


@pick()
@given(st.none())
def test_invb25_every_default_config_value_survives_the_json_round_trip(_):
    assert json.loads(json.dumps(DEFAULT_CONFIG)) == DEFAULT_CONFIG


@pick("invb_slow")
@given(st.binary(max_size=60))
def test_invb26_stored_config_reads_damage_as_none_never_raises(blob):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "config.json"
        assert stored_config(path) == {}  # absent: {}
        path.write_bytes(blob)
        try:
            expected = json.loads(blob.decode("utf-8"))
        except (ValueError, RecursionError):
            expected = None
        assert stored_config(path) == expected


@pick()
@given(st.one_of(st.none(), st.text(max_size=5), st.integers(), st.booleans()), st.booleans())
def test_invb27_one_line_and_seconds_ok_match_their_written_rules(value, optional):
    expect_line = (
        optional
        if value is None
        else isinstance(value, str) and value != "" and not set(value) & set("\n\r\0")
    )
    assert one_line(value, optional) is expect_line
    assert seconds_ok(value) is (type(value) is int and 1 <= value <= 86400)


_OLD_TABLE = """CREATE TABLE attempt_journal (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, attempt_id TEXT NOT NULL,
    phase TEXT NOT NULL CHECK (phase IN
        ('DISPATCHED', 'WORKER_STARTED', 'CANDIDATE', 'VERIFYING', 'NOTARIZING', 'FINISHED')),
    detail TEXT NOT NULL DEFAULT '', at TEXT NOT NULL)"""
_OLD_PHASES = ["WORKER_STARTED", "CANDIDATE", "VERIFYING", "NOTARIZING", "FINISHED"]


def _old_db(path: Path, rows: list[tuple[str, str, str, str]]) -> None:
    conn = sqlite3.connect(path)
    conn.execute(_OLD_TABLE)
    conn.executemany(
        "INSERT INTO attempt_journal (task_id, attempt_id, phase, detail, at) VALUES (?,?,?,?,?)",
        [(t, a, p, d, "2026-01-01T00:00:00+00:00") for t, a, p, d in rows],
    )
    conn.commit()
    conn.close()


_ROW = st.tuples(
    st.sampled_from(["t1", "t2"]),
    st.sampled_from(["a1", "a2"]),
    st.sampled_from(_OLD_PHASES),
    st.sampled_from(["", "FAILED", "COMPLETED"]),
)


@pick("invb_slow")
@given(st.lists(_ROW, max_size=6), st.booleans())
def test_invb28_migrating_an_old_journal_keeps_every_row_and_is_idempotent(rows, dispatch_once):
    rows = list(rows)
    if dispatch_once:
        rows.insert(0, ("t1", "a1", "DISPATCHED", ""))
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "journal.db"
        _old_db(path, rows)
        before = {t: [(a, p, d) for (tt, a, p, d) in rows if tt == t] for t in ("t1", "t2")}
        journal = Journal(path)
        for _ in range(2):  # the second open must change nothing
            journal = Journal(path)
            for task, expected in before.items():
                got = [(e.attempt_id, e.phase, e.detail) for e in journal.entries(task)]
                assert got == expected
                assert all(e.boot == "" and e.uncomparable == "" for e in journal.entries(task))
        conn = sqlite3.connect(path)
        if rows:  # row triggers: an empty table has nothing to refuse
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("UPDATE attempt_journal SET detail = 'x'")
            with pytest.raises(sqlite3.DatabaseError, match="append-only"):
                conn.execute("DELETE FROM attempt_journal")
        conn.close()
        journal.record("t1", "a9", "TEST_SOURCE", "bundle")  # the widened CHECK now accepts it
        assert journal.entries("t1")[-1].phase == "TEST_SOURCE"


@pick("invb_slow")
@given(st.lists(_ROW, max_size=4))
def test_invb29_a_refused_migration_leaves_the_old_file_untouched(rows):
    """Two DISPATCHED rows for one task: Journal() raises and nothing is half-migrated."""
    rows = [*rows, ("t1", "a1", "DISPATCHED", ""), ("t1", "a2", "DISPATCHED", "")]
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "journal.db"
        _old_db(path, rows)

        def snapshot():
            conn = sqlite3.connect(path)
            try:
                return (
                    conn.execute("SELECT * FROM attempt_journal ORDER BY seq").fetchall(),
                    conn.execute(
                        "SELECT type, name, sql FROM sqlite_master ORDER BY name"
                    ).fetchall(),
                )
            finally:
                conn.close()

        before = snapshot()
        with pytest.raises(JournalIntegrityViolation):
            Journal(path)
        assert snapshot() == before


@pick("invb_slow")
@given(st.lists(st.sampled_from(["WORKER_STARTED", "CANDIDATE", "VERIFYING"]), max_size=5))
def test_invb30_records_read_back_in_insert_order_per_task(phases):
    other = "t2"
    with tempfile.TemporaryDirectory() as tmp:
        journal = Journal(Path(tmp) / "journal.db")
        journal.record("t1", "a", "DISPATCHED")
        for index, phase in enumerate(phases):
            journal.record(other, "x", phase, str(index))
            journal.record("t1", "a", phase, str(index))
        got = journal.entries("t1")
        assert [e.phase for e in got] == ["DISPATCHED", *phases]
        assert [e.detail for e in got[1:]] == [str(i) for i in range(len(phases))]
        assert all(e.task_id == "t1" for e in got)

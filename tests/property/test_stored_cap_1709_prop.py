"""#1709 (Refs #1515) as a property. No reader of a notary row parses a stored JSON value over the
size cap: every column, the expected identity included, is read as it is up to the cap and is
withheld one byte over, by the verdict, the row binding and the attest read-back alike."""

from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork.notary import Notary
from cairnwork.notary_binding import IDENTITY_UNREADABLE, MAX_STORED_JSON_BYTES
from cairnwork_attest.record import RecordMalformed, read_record
from tests.attest.binding_helpers import notarize_bound, producer

COLUMNS = ["request_json", "response_json", "binding_json", "expected_identity"]


@pytest.fixture(scope="module")
def ledger(tmp_path_factory):
    top = tmp_path_factory.mktemp("cap1709")
    run = notarize_bound(top / "s", producer(top))
    return top / "s" / "notary.sqlite", run["task"], run["attempt"]


def _pad(db: Path, column: str, total: int) -> None:
    """Pad one stored value with JSON whitespace to ``total`` bytes: same value, other size."""
    conn = sqlite3.connect(db)
    try:
        conn.execute("DROP TRIGGER core_verifications_no_update")
        (text,) = conn.execute(f"SELECT {column} FROM core_verifications").fetchone()  # noqa: S608
        padded = text + " " * (total - len(text.encode()))
        conn.execute(f"UPDATE core_verifications SET {column} = ?", (padded,))  # noqa: S608
        conn.commit()
    finally:
        conn.close()


def _read_all(db: Path, task: str, attempt: str, candidate: str):
    """The three readers' answers, and the byte length of each text they parsed."""
    parsed: list[int] = []
    real = json.loads

    def loads(value, *args, **kwargs):
        if isinstance(value, str):
            parsed.append(len(value.encode()))
        return real(value, *args, **kwargs)

    with mock.patch.object(json, "loads", loads):
        notary = Notary(db)
        verdict = notary.verdict(task, attempt, expected_candidate=candidate)
        row = notary.row_binding(task, attempt)
        try:
            read_record(db, task, attempt)
            code = ""
        except RecordMalformed as err:
            code = err.code
    return verdict, row, code, parsed


@settings(max_examples=12)
@given(st.sampled_from(COLUMNS), st.sampled_from([-4096, -1, 0, 1, 2, 4096]))
@example("expected_identity", 1)  # the bug: the identity was parsed whole
@example("request_json", 1)  # the bug: the attest read-back had no cap
@example("response_json", 1)
@example("binding_json", 1)
@example("expected_identity", 0)
@example("request_json", 0)
def test_a_value_over_the_cap_is_never_parsed_by_any_reader(ledger, column, over):
    source, task, attempt = ledger
    conn = sqlite3.connect(source)
    try:
        (candidate,) = conn.execute("SELECT candidate_commit FROM core_verifications").fetchone()
    finally:
        conn.close()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(shutil.copy(source, Path(tmp) / "notary.sqlite"))
        _pad(db, column, MAX_STORED_JSON_BYTES + over)
        verdict, row, code, parsed = _read_all(db, task, attempt, candidate)
    case = f"{column} at cap{over:+d}"
    biggest = max(parsed)
    assert biggest <= MAX_STORED_JSON_BYTES, f"{case}: parsed {biggest} bytes"
    withheld = over > 0
    assert verdict is not None and verdict.verified is (not withheld), f"{case}: {verdict!r:.200}"
    unreadable = row is not None and row.identity_problem == IDENTITY_UNREADABLE
    assert unreadable is withheld, f"{case}: {row!r}"
    # read_record does not read the expected identity
    refused = withheld and column != "expected_identity"
    assert code == ("RECORD_TOO_LARGE" if refused else ""), f"{case}: {code!r}"

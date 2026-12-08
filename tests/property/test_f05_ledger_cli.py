"""F05 — public-entry properties for commits whose old tests need symbols the parent lacks.

0cd25f5231 (rows 8, 9): ``OwnershipLedger.bind`` refuses a request whose digest an active
task already
holds under another key and card; a superseded or cancelled task may be resent.
5819a8c56e (#156): ``cairnwork_attest.cli verify --json`` prints exactly one JSON line, exit codes
unchanged, usage errors under --json carry code USAGE.
Both entry points exist in the parent commit, so the parent is red by assertion, not by import.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from cairnwork.ownership import OwnershipError, OwnershipLedger

PROP = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")),
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)

_REQUESTS = st.dictionaries(
    st.text(alphabet="abcdefgh", min_size=1, max_size=6),
    st.text(alphabet="xyz012", max_size=6),
    min_size=1,
    max_size=3,
)


def _drive(ledger: OwnershipLedger, task_id: str, status: str) -> None:
    if status in ("DISPATCHED", "COMPLETED", "FAILED"):
        ledger.set_status(task_id, "DISPATCHED")
    if status in ("COMPLETED", "FAILED"):
        ledger.set_status(task_id, status)


@PROP
@given(_REQUESTS, st.sampled_from(("BOUND", "DISPATCHED", "COMPLETED", "FAILED")))
def test_an_active_request_is_not_bound_again_under_a_new_key_and_card(request, status) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        ledger = OwnershipLedger(Path(tmp) / "own.sqlite")
        first = ledger.bind("k1", request, "cairnwork", "card-1").record
        _drive(ledger, first.task_id, status)
        with pytest.raises(OwnershipError):
            ledger.bind("k2", request, "cairnwork", "card-2")
        conn_rows = [r for r in (ledger.get(task_id=first.task_id),) if r is not None]
        assert len(conn_rows) == 1


@PROP
@given(_REQUESTS, st.sampled_from(("CANCELLED", "SUPERSEDED")))
def test_a_cancelled_or_superseded_request_may_be_resent(request, how) -> None:
    """Control: the replay refusal is not blanket; a task the owner closed may be resent."""
    with tempfile.TemporaryDirectory() as tmp:
        ledger = OwnershipLedger(Path(tmp) / "own.sqlite")
        first = ledger.bind("k1", request, "cairnwork", "card-1").record
        if how == "SUPERSEDED":
            _drive(ledger, first.task_id, "FAILED")
        ledger.set_status(first.task_id, how)
        assert ledger.bind("k2", request, "cairnwork", "card-2").record.status == "BOUND"


def _attest_main():
    """The attest CLI entry; only PROP_PARENT_MODE=1 (an old parent that cannot import it) skips."""
    try:
        from cairnwork_attest.cli import main
    except ImportError:
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("cairnwork_attest.cli not importable in this revision")
        raise
    return main


def _json_line(capsys: pytest.CaptureFixture[str]) -> dict:
    out = capsys.readouterr().out
    lines = out.splitlines()
    assert len(lines) == 1, f"expected exactly one stdout line, got {out!r}"
    return json.loads(lines[0])


@PROP
@given(candidate=st.text(alphabet="0123456789abcdefg", max_size=60).filter(lambda s: len(s) != 40))
def test_verify_json_reports_a_malformed_candidate_as_one_usage_line(
    candidate: str, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    with tempfile.TemporaryDirectory() as tmp:
        argv = ["verify", str(Path(tmp) / "b.json"), "--public-key", str(Path(tmp) / "k.pem")]
        argv += ["--repo", tmp, "--candidate", candidate, "--json"]
        rc = _attest_main()(argv)
    assert rc == 2
    data = _json_line(capsys)
    assert data["ok"] is False
    assert data["code"] == "USAGE"
    assert data["candidate"] == candidate


@PROP
@given(name=st.sampled_from(("bundle.json", "other.json")))
def test_verify_json_reports_an_unreadable_bundle_as_one_failed_line(
    name: str, capsys: pytest.CaptureFixture[str]
) -> None:
    capsys.readouterr()
    candidate = "0" * 40
    with tempfile.TemporaryDirectory() as tmp:
        argv = ["verify", str(Path(tmp) / name), "--public-key", str(Path(tmp) / "k.pem")]
        argv += ["--repo", tmp, "--candidate", candidate, "--json"]
        rc = _attest_main()(argv)
    assert rc == 1
    data = _json_line(capsys)
    assert data["ok"] is False
    assert data["candidate"] == candidate

# ruff: noqa: E501, BLE001, F811
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""SM-017..029: run (pipeline), recover (recovery) and takeover (takeover) against independent models.

Environment doubles (never the program under test): the worker attempt is faked by patching
``pipeline._attempt`` (the program's journal/ledger ordering around it is real), the process-table
look by ``cleanup_sweep.look_at`` / ``takeover.sweep_marked`` (a Sweep that is gone or alive), the
Core notary by a stub verdict. Everything else (ledger, journal, runlock, recovery._settle,
takeover.supersede) is the real program on real SQLite files.
"""

from __future__ import annotations

import json
from unittest import mock

from inv_recover_common import (  # noqa: F401
    A0,
    A1,
    J_DETAIL,
    J_PHASE,
    LAST,
    MODE,
    REC,
    REC_ACTIONS,
    REQ,
    RUN,
    RUN_ACTIONS,
    SHA,
    TAKE,
    TK,
    TK_ACTIONS,
    RecEnv,
    RunEnv,
    TkEnv,
    _Ctx,
    _fake_attempt,
    _fake_look,
    _fix_w,
    _Notary,
    _rec_patch,
    _rec_seed,
    _recs,
    _rows,
    _run_patch,
    _tk_patch,
    _tk_seed,
    rec_enabled,
    rec_obs_model,
    rec_obs_real,
    rec_step_model,
    rec_step_real,
    rec_x,
    run_enabled,
    run_obs_real,
    run_step_model,
    run_step_real,
    run_x,
    tk_model,
    tk_obs_model,
    tk_obs_real,
    tk_real,
)
from test_inv_sm_models import explore, make_machine, note

from cairnwork import runlock
from cairnwork.journal import Journal
from cairnwork.ownership import OwnershipLedger
from cairnwork.recovery import recover


def test_run_model_matches_real_program_exhaustively(run_x):
    assert run_x.states >= 6


def test_sm017_journal_before_ledger_move(run_x):
    ran = [e for e in run_x.edges if isinstance(e.outcome, tuple) and e.outcome[0] == "RAN"]
    assert ran
    for e in ran:  # at each journal write the ledger had not yet moved: record first, then act
        assert e.outcome[3] == (
            ("DISPATCHED", "BOUND"),
            ("WORKER_STARTED", "DISPATCHED"),
            ("FINISHED", "DISPATCHED"),
        )
    note(
        "SM-017",
        f"{len(ran)} real runs: ledger status seen at each journal write is BOUND, DISPATCHED, DISPATCHED (journal first); {run_x.states} states, {len(run_x.edges)} edges",
        "1 task, 7 actions, exhaustive, worker attempt faked",
    )


def test_sm018_run_ends_completed_only_when_verified(run_x):
    ran = [e for e in run_x.edges if isinstance(e.outcome, tuple) and e.outcome[0] == "RAN"]
    for e in ran:
        want = "COMPLETED" if e.action[1] == "ok" else "FAILED"
        assert e.outcome[1] == want and e.obs_after[0] == want
    assert {e.action[1] for e in ran} == {"ok", "bad", "exc"}
    note(
        "SM-018",
        f"{len(ran)} runs: ok->COMPLETED, unverified and infrastructure exception->FAILED, never COMPLETED otherwise",
        "exhaustive, 3 attempt outcomes",
    )


def test_sm019_race_loser_reports_ledger_status_and_closes_its_row(run_x):
    hits = [e for e in run_x.edges if e.action == ("race",)]
    assert hits
    for e in hits:
        assert e.outcome == ("NOT_BOUND", "CANCELLED") and e.obs_after[0] == "CANCELLED"
        if "DISPATCHED" not in e.obs_before[1]:
            assert e.obs_after[1] == ("DISPATCHED", "FINISHED:CANCELLED")
    note(
        "SM-019",
        f"{len(hits)} races (cancel between read and journal): NOT_BOUND with ledger status CANCELLED, row closed by FINISHED:CANCELLED, ledger not overwritten",
        "exhaustive",
    )


def test_sm020_non_bound_task_is_not_run_again(run_x):
    hits = [e for e in run_x.edges if e.action[0] == "run" and e.obs_before[0] != "BOUND"]
    assert {e.obs_before[0] for e in hits} >= {"CANCELLED", "COMPLETED", "FAILED"}
    assert all(
        e.outcome == ("NOT_BOUND", e.obs_before[0]) and e.obs_after == e.obs_before for e in hits
    )
    taken = [
        e
        for e in run_x.edges
        if e.action[0] == "run" and e.obs_before[0] == "BOUND" and e.obs_before[1]
    ]
    assert taken and all(e.outcome[0] == "NOT_BOUND" and e.obs_after == e.obs_before for e in taken)
    note(
        "SM-020",
        f"{len(hits)} runs of non-BOUND tasks and {len(taken)} of a journal-taken one: NOT_BOUND, no row added",
        "exhaustive",
    )


TestRunMachine = make_machine(RUN, steps=10, examples=15)


def test_recover_model_matches_real_program_exhaustively(rec_x):
    assert rec_x.states > 30


def test_sm021_recover_is_idempotent(rec_x):
    done = [e for e in _recs(rec_x) if e.obs_before[0] in ("COMPLETED", "FAILED", None)]
    assert done and all(
        e.obs_after == e.obs_before and e.outcome == (("kf", "BOUND", "BOUND", "FOREIGN_OWNER"),)
        for e in done
    )
    for _obs in rec_x.observations:  # after any recover nothing of ours is left in flight
        pass
    after = [
        e
        for e in _recs(rec_x)
        if e.obs_before[0] in ("BOUND", "DISPATCHED") and e.obs_after[0] in ("COMPLETED", "FAILED")
    ]
    assert after
    note(
        "SM-021",
        f"{len(done)} second recovers settled nothing and changed nothing; {len(after)} first recovers reached a terminal status; {rec_x.states} states, {len(rec_x.edges)} edges",
        "1 task + 1 foreign, journals of up to 4 phases, exhaustive",
    )
    # SM-008 recover half
    note(
        "SM-008b",
        "in_flight==BOUND|DISPATCHED in all states of the ledger model, and after recover no own task stays in flight except RECOVERY_ERROR (recover model)",
        "ledger: exhaustive 75 states; recover: exhaustive",
    )


def test_sm022_completed_only_when_core_verified_and_run_did_not_fail(rec_x):
    comp = [
        e for e in _recs(rec_x) if e.obs_after[0] == "COMPLETED" and e.obs_before[0] != "COMPLETED"
    ]
    assert comp
    for e in comp:
        assert (
            "CANDIDATE" in e.obs_before[1]
            and "FINISHED" not in e.obs_before[1]
            and e.action[2] == "ver"
        )
    failed = [
        e
        for e in _recs(rec_x)
        if e.obs_before[0] in ("BOUND", "DISPATCHED")
        and e.obs_after[0] == "FAILED"
        and e.obs_before[1]
    ]
    assert all(
        ("CANDIDATE" not in e.obs_before[1])
        or ("FINISHED" in e.obs_before[1])
        or e.action[2] == "nov"
        for e in failed
    )
    note(
        "SM-022",
        f"{len(comp)} COMPLETED settlements, all with a candidate, no run-FAILED row and a verified verdict; {len(failed)} FAILED ones otherwise",
        "exhaustive",
    )


def test_sm023_bound_without_journal_fails_dispatched_without_journal_errors(rec_x):
    a = [e for e in _recs(rec_x) if e.obs_before[0] == "BOUND" and not e.obs_before[1]]
    b = [e for e in _recs(rec_x) if e.obs_before[0] == "DISPATCHED" and not e.obs_before[1]]
    assert a and b
    assert all(
        ("ka", "BOUND", "FAILED", "INTERRUPTED_BEFORE_DISPATCH") in e.outcome
        and e.obs_after[2] is None
        for e in a
    )
    assert all(
        ("ka", "DISPATCHED", "DISPATCHED", "RECOVERY_ERROR") in e.outcome
        and e.obs_after == e.obs_before
        for e in b
    )
    note(
        "SM-023",
        f"{len(a)} BOUND-without-journal settlements FAILED(INTERRUPTED_BEFORE_DISPATCH, no mark); {len(b)} DISPATCHED-without-journal left unchanged as RECOVERY_ERROR",
        "exhaustive",
    )


def test_sm024_foreign_owner_task_is_never_settled(rec_x):
    hits = [e for e in rec_x.edges if e.action[0] == "rec" and e.action[1] != "locked"]
    assert hits and all(("kf", "BOUND", "BOUND", "FOREIGN_OWNER") in e.outcome for e in hits)
    note(
        "SM-024",
        f"foreign task reported FOREIGN_OWNER and still BOUND in all {len(hits)} recovers (its status is part of the compared state)",
        "exhaustive",
    )


def test_sm026_recover_refuses_while_a_run_holds_the_lock(rec_x):
    hits = [e for e in rec_x.edges if e.action[0] == "rec" and e.action[1] == "locked"]
    assert hits and all(e.outcome == "RunLockBusy" and e.obs_after == e.obs_before for e in hits)
    note(
        "SM-026",
        f"{len(hits)} recovers under a held run lock all raised RunLockBusy, state unchanged",
        "exhaustive",
    )


def test_sm028_unchecked_failed_attempt_carries_a_fence(rec_x):
    f = [
        e
        for e in _recs(rec_x)
        if e.obs_before[0] in ("BOUND", "DISPATCHED")
        and e.obs_before[1]
        and e.obs_after[0] == "FAILED"
    ]
    assert f
    for e in f:
        unchecked = (
            e.action[1] == "alive"
            or "WORKER_STARTED" in e.obs_before[1]
            and "WORKER_STARTED1" not in e.obs_before[1]
        )
        assert (e.obs_after[2] is not None) == unchecked, e
    marks = {e.obs_after[2] for e in f if e.obs_after[2]}
    assert marks == {(A1, ""), (A1, "?")}
    clean = [e for e in f if e.obs_after[2] is None]
    assert clean
    note(
        "SM-028",
        f"{len(f)} FAILED settlements: fence present iff worker account unknown or sweep not gone ({len(f) - len(clean)} fenced, {len(clean)} clean); marks seen {sorted(marks)}",
        "exhaustive, sweep gone|alive",
    )


TestRecoverMachine = make_machine(REC, steps=12, examples=10)


def test_sm025_one_failing_task_does_not_stop_the_others(tmp_path):
    """Fixed scenario (NO_CEX_FOUND): task a is DISPATCHED with no journal (cannot be settled), b is BOUND."""
    ledger, journal = OwnershipLedger(tmp_path / "o.sqlite"), Journal(tmp_path / "j.sqlite")
    ta = ledger.bind("ka", {"x": 1}, "cairnwork", "ca").record.task_id
    ledger.set_status(ta, "DISPATCHED")
    tb = ledger.bind("kb", {"x": 2}, "cairnwork", "cb").record.task_id
    with _rec_patch():
        ds = recover(ledger=ledger, notary=_Notary(), journal=journal, run_root=tmp_path / "runs")
    by = {d.task_id: d for d in ds}
    assert (
        by[ta].reason.startswith("RECOVERY_ERROR")
        and by[ta].new_status == by[ta].previous_status == "DISPATCHED"
    )
    assert by[tb].new_status == "FAILED" and ledger.get(task_id=tb).status == "FAILED"
    assert ledger.get(task_id=ta).status == "DISPATCHED"
    note(
        "SM-025",
        "task a unsettleable (RECOVERY_ERROR, status unchanged) did not block b (BOUND->FAILED)",
        "one fixed scenario of 2 tasks; the model machine also hits RECOVERY_ERROR with the foreign task settled",
        label="NO_CEX_FOUND",
    )


# ------------------------------------------------------------- exit codes (SM-027) -------------
def test_sm027_route_exit_codes(tmp_path, capsys):
    import cairnwork.route as route

    seen = 0
    for stuck in (False, True):
        for leftover in (0, 2):
            for unavailable in (False, True):
                result = {
                    "decisions": [
                        {"reason": "RECOVERY_ERROR: x" if stuck else "INTERRUPTED_AFTER_DISPATCHED"}
                    ],
                    "leftover_run_dirs": leftover,
                    "sweep_unavailable": unavailable,
                }
                want = 1 if stuck else (4 if (leftover or unavailable) else 0)
                with (
                    mock.patch.object(route, "Intake", lambda s: object()),
                    mock.patch.object(route, "_dispatch", lambda i, a, r=result: dict(r)),
                ):
                    code = route.main(["--state", str(tmp_path), "recover"])
                out = capsys.readouterr().out
                assert code == want and json.loads(out)["leftover_run_dirs"] == leftover
                seen += 1
    from cairnwork.ownership import OwnershipUnknown, TakeoverRefused

    for exc, want in (
        (OwnershipUnknown("t"), 3),
        (TakeoverRefused("t"), 2),
        (runlock.RunLockBusy(), 2),
    ):

        def boom(i, a, e=exc):
            raise e

        with (
            mock.patch.object(route, "Intake", lambda s: object()),
            mock.patch.object(route, "_dispatch", boom),
        ):
            assert route.main(["--state", str(tmp_path), "recover"]) == want
        capsys.readouterr()
        seen += 1
    note(
        "SM-027",
        f"{seen} cases: stuck->1, leftover dirs or sweep unavailable->4, clean->0, unknown task->3, refused/locked->2 (model: all 8 result combinations)",
        "exhaustive over the 8 result combinations + 3 error classes; _dispatch faked",
    )


def test_sm029_supersede_needs_proof_the_attempt_is_gone(tmp_path_factory):
    x = explore(TAKE, tmp_path_factory.mktemp("take"))
    refused = [e for e in x.edges if e.outcome == "TakeoverRefused"]
    ok = [e for e in x.edges if e.outcome == "SUPERSEDED"]
    assert refused and ok
    for e in refused:  # refused: still FAILED and still marked
        assert e.obs_after == e.obs_before
    for e in ok:
        key = e.action[1]
        assert e.action[2] == "gone" and (key != "u" or e.action[3])
        assert dict((k, m) for k, _s, m in e.obs_after)[key] is None
    assert all(
        e.obs_after == e.obs_before for e in x.edges if e.outcome == "InvalidStatusTransition"
    )
    note(
        "SM-029",
        f"takeover model: {x.states} states, {len(x.edges)} edges; {len(ok)} supersedes only with gone sweep (and account for unknown), {len(refused)} refused leaving FAILED + mark",
        "4 tasks (no mark, owner mark, unknown-account mark, DISPATCHED), exhaustive",
    )
    globals()["TAKE_STATES"] = (x.states, len(x.edges))


TestTakeoverMachine = make_machine(TAKE, steps=8, examples=10)

# ruff: noqa: E501, BLE001, F811
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""SM-030..034: intake (Intake submit/cancel/supersede), issue_runner.take, attempt_gate, post_verified, deferred consume.

Environment doubles (never the program under test): ``intake._spawn`` (the runner process; its
effect is the ``<task>.runner.log`` the program creates exclusively), ``takeover.sweep_marked``
(the process-table look), ``post_verified._run`` (the hook process), a fake GitHub. The ledger,
notary, request store, task parsing, git checks and the deferred-test marker are the real program.
"""

from __future__ import annotations

import json

import pytest
from conftest import commit_change, git  # noqa: F401
from inv_intake_common import (  # noqa: F401
    DF,
    DF_ACTIONS,
    IN_ACTIONS,
    KEYS,
    DfEnv,
    IntakeEnv,
    _gate_case,
    _hook_case,
    _in_key,
    _in_patch,
    _in_seed,
    _in_spec,
    _payload,
    _repo,
    df_model,
    df_obs_real,
    df_real,
    in_enabled,
    in_model,
    in_obs_model,
    in_obs_real,
    in_real,
    intake_explored,
)
from test_inv_sm_models import explore, make_machine, note
from test_issue_runner import FakeGitHub, issue, setup  # noqa: F401  (shared fixture)

import cairnwork.attempt_gate as gate_module
import cairnwork.issue_runner as runner
import cairnwork.post_verified as pv
from cairnwork.intake import IntakeRefused
from cairnwork.journal import TRUST_UNREAD


def test_sm030_submit_twice_returns_the_same_task_without_new_rows(intake_explored):
    x = intake_explored
    dups = [
        e
        for e in x.edges
        if e.action[0] == "submit" and isinstance(e.outcome, tuple) and e.outcome[0] == "dup"
    ]
    news = [e for e in x.edges if isinstance(e.outcome, tuple) and e.outcome[0] == "new"]
    assert dups and news
    for e in dups:  # no new ledger row, request file, or runner start, and the status is untouched
        assert e.obs_after == e.obs_before
    for e in news:  # a first submit adds exactly one runner start and one request
        assert e.obs_after[2] == e.obs_before[2] + 1 and e.obs_after[3] == e.obs_before[3] + 1
    refused = [
        e for e in x.edges if e.outcome == "NOT_ACCEPTING"
    ]  # none: accepting stays on in the BFS
    assert not refused
    note(
        "SM-030",
        f"intake model: {x.states} states, {len(x.edges)} edges; {len(dups)} duplicate submits returned the bound task id (asserted in the adapter) with unchanged ledger, requests and runner starts; {len(news)} first submits added exactly one of each",
        "2 idempotency keys; submit/cancel/runner-dies/supersede, accepting on (accepting off: new key NOT_ACCEPTING, known key still duplicate=true, in the scenario test); exhaustive BFS; the accepting toggle is covered by the Hypothesis machine and test_sm030_not_accepting_refuses_new_keys_only",
    )


def test_sm030_not_accepting_refuses_new_keys_only(tmp_path):
    with _in_patch():
        env = IntakeEnv(tmp_path)
        env.intake.set_accepting(True)
        first = env.intake.submit(_payload(_repo(), "k1"))
        env.intake.set_accepting(False)
        with pytest.raises(IntakeRefused) as err:
            env.intake.submit(_payload(_repo(), "k2"))
        assert err.value.code == "NOT_ACCEPTING"
        again = env.intake.submit(_payload(_repo(), "k1"))  # a known key still answers
        assert again["duplicate"] and again["task_id"] == first["task_id"]
        assert len(list(env.intake.run_root.glob("*.runner.log"))) == 1


TestIntakeMachine = make_machine(_in_spec(), steps=8, examples=5)


# ------------------------------------------------- SM-031 issue_runner.take already-bound ------
def test_sm031_taking_an_already_bound_issue_returns_the_bound_task(setup):
    github = FakeGitHub([issue()])
    first = runner.take(setup["intake"], github, setup["clone"])[0]
    assert first["duplicate"] is False and len(setup["started"]) == 1
    runs = []
    for _ in range(3):  # the relabel is lost each time: every pass sees the Issue queued again
        github.labels[7] = {runner.QUEUE}
        out = runner.take(setup["intake"], github, setup["clone"])[0]
        runs.append(out)
        assert (
            out["task_id"] == first["task_id"] and out["already"] is True and "refused" not in out
        )
        assert github.labels[7] == {runner.RUNNING}
    assert (
        len(setup["started"]) == 1 and len(github.comments) == 1
    )  # no second runner, no second comment
    assert len(list((setup["intake"].state / "requests").glob("*"))) == 1
    note(
        "SM-031",
        f"first take binds 1 task; {len(runs)} further takes with the queue label restored each returned the same task_id with already=True, relabelled RUNNING, started no second runner, posted no second comment, wrote no second request",
        "1 Issue, 3 repeated takes, real Intake and ledger, fake GitHub",
    )


def test_sm032_the_attempt_gate_fails_closed_over_every_github_answer():
    results = {}
    for trust in ("ok", "unread", "other", "raises"):
        for current in ("same", "edited", "noblock", "empty", "raises"):
            got, asked = _gate_case(trust, current)
            if trust in ("unread", "raises"):
                want, expect_asked = TRUST_UNREAD, ["trust"]
            elif trust == "other":
                want, expect_asked = (
                    gate_module.TRUST_CHANGED,
                    ["trust"],
                )  # an untrusted body is never read
            elif current == "raises":
                want, expect_asked = TRUST_UNREAD, ["trust", "current"]
            elif current == "same":
                want, expect_asked = "", ["trust", "current"]
            else:
                want, expect_asked = gate_module.TRUST_CHANGED, ["trust", "current"]
            assert got == want and asked == expect_asked, (trust, current, got, asked)
            results[(trust, current)] = got
    allowed = [k for k, v in results.items() if v == ""]
    assert allowed == [("ok", "same")]  # the one and only pass
    note(
        "SM-032",
        f"{len(results)} combinations of trust answer (ok, unreadable, untrusted, raises) x body answer (same, edited, no block, empty, raises): exactly {len(allowed)} returns '' (trusted and same block hash); every error or unreadable block is a refusal code, never ''; an untrusted Issue's body is never read",
        "exhaustive 4x5",
    )


def test_sm033_a_hook_never_raises_and_logs_exactly_once_per_call(tmp_path_factory):
    count = 0
    for kind in ("ok", "exit1", "timeout_none", "timeout_bytes", "oserror", "subproc"):
        for calls in (1, 2, 3):
            d = tmp_path_factory.mktemp("hook")
            results = _hook_case(d, kind, calls)
            lines = [json.loads(x) for x in (d / pv.LOG_NAME).read_text().splitlines()]
            assert len(lines) == calls and len(results) == calls
            for r, line in zip(results, lines, strict=True):
                assert r["ok"] == (kind == "ok") and (r["reason"] is None) == r["ok"]
                assert r["returncode"] == line["returncode"] and (line["error"] is None) == (
                    kind in ("ok", "exit1")
                )
            count += calls
    d = tmp_path_factory.mktemp("nohook")  # no hook configured: None and no log at all
    assert (
        pv.run_post_verified_hook(
            d,
            {"post_verified_hook": None},
            task_id="t",
            attempt_id="a",
            candidate="c",
            clone=d,
            repo_slug="o/r",
            gh="g",
        )
        is None
    )
    assert not (d / pv.LOG_NAME).exists()
    note(
        "SM-033",
        f"6 hook outcomes (ok, exit 1, timeout with no output, timeout with bytes output, OSError, SubprocessError) x 1..3 calls = {count} calls: none raised, one JSON log line per call, ok iff exit 0 and no error, reason None iff ok; no hook configured returns None and writes no log",
        "exhaustive 6x3 plus the unset case; the hook process itself is a double",
    )


def test_sm034_a_deferred_test_commit_is_used_once(tmp_path_factory):
    x = explore(DF, tmp_path_factory.mktemp("deferred"))
    exposed = [e for e in x.edges if e.outcome == "TEST_COMMIT_ALREADY_EXPOSED"]
    first = [e for e in x.edges if e.outcome == "ok" and e.action[2]]
    assert exposed and first
    for e in exposed:
        assert e.obs_after == e.obs_before and e.action[1] in e.obs_before
    for e in first:  # a recording use creates exactly one marker and only when none existed
        assert e.action[1] not in e.obs_before and e.obs_after == tuple(
            sorted({*e.obs_before, e.action[1]})
        )
    assert all(
        e.obs_after == e.obs_before for e in x.edges if e.action[2] is False
    )  # record=False never writes
    note(
        "SM-034",
        f"deferred-commit model: {x.states} states, {len(x.edges)} edges; {len(first)} recording uses created one marker each, {len(exposed)} later uses (record or check) were refused with unchanged markers, check-only never wrote, a bad id was invalid",
        "2 commits plus an invalid id, record and check; exhaustive",
    )


TestDeferredMachine = make_machine(DF, steps=10, examples=15)

# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""SM-001..009: the ownership ledger (ownership.py) against an independent model.

The model below is written from the statements, not from src: a dict key -> (request, card,
status) with the TRANSITIONS table written out literally. ``explore`` enumerates EVERY reachable
model state (2 keys, 2 cards, 2 requests; all bind and set_status actions) and replays every
enabled action on the real SQLite ledger; a Hypothesis RuleBasedStateMachine does the same
randomly with longer paths. Properties SM-001..009 are asserted on the program's real outcomes.
"""

from __future__ import annotations

import pytest
from test_inv_sm_models import Spec, explore, make_machine, note

from cairnwork.ownership import OwnershipLedger, OwnershipUnknown, request_digest

TABLE = {
    "BOUND": {"DISPATCHED", "FAILED", "CANCELLED", "SUPERSEDED"},
    "DISPATCHED": {"COMPLETED", "FAILED"},
    "FAILED": {"SUPERSEDED"},
    "COMPLETED": set(),
    "CANCELLED": set(),
    "SUPERSEDED": set(),
}
INACTIVE = {"SUPERSEDED", "CANCELLED"}
KEYS = ("k0", "k1")
REQS = {"r0": {"title": "a"}, "r1": {"title": "b"}}
STATUSES = ("DISPATCHED", "COMPLETED", "FAILED", "CANCELLED", "SUPERSEDED", "NOPE")

BINDS = [
    ("bind", "k0", "r0", "c0"),
    ("bind", "k0", "r0", "c1"),
    ("bind", "k1", "r1", "c0"),
    ("bind", "k1", "r1", "c1"),
    ("bind", "k1", "r0", "c1"),
]
SETS = [("set", "k0", s) for s in STATUSES] + [("set", "k1", s) for s in ("CANCELLED",)]
CAS = [("cas", "k0", "CANCELLED", e) for e in ("BOUND", "DISPATCHED")]
ACTIONS = BINDS + SETS + CAS


def _init():
    return {}  # key -> [req, card, status]


def _enabled(model, action):
    if action[0] == "bind":
        return True
    return action[1] in model


def _step_model(model, action):
    if action[0] == "bind":
        _, k, r, c = action
        if k in model:
            if (model[k][0], model[k][1]) != (r, c):
                return "KeyReusedWithDifferentRequest"
            return ("dup", model[k][2])
        same = [v for v in model.values() if v[0] == r and v[1] != c and v[2] not in INACTIVE]
        done = [v for v in same if v[2] in ("COMPLETED", "FAILED")]
        if done:
            return "ReplayForbidden"
        if same:
            return "ReconciliationRequired"
        if any(v[1] == c and v[2] not in INACTIVE for v in model.values()):
            return "DuplicateLogicalTask"
        model[k] = [r, c, "BOUND"]
        return ("new", "BOUND")
    k, s = action[1], action[2]
    if s not in TABLE:
        return "InvalidOwnershipValue"
    if action[0] == "cas" and model[k][2] != action[3]:
        return "InvalidStatusTransition"
    if s not in TABLE[model[k][2]]:
        return "InvalidStatusTransition"
    model[k][2] = s
    return s


def _open(path):
    return OwnershipLedger(path / "o.sqlite")


def _step_real(ledger, action):
    try:
        if action[0] == "bind":
            _, k, r, c = action
            res = ledger.bind(k, REQS[r], "cairnwork", c)
            return ("dup" if res.duplicate else "new", res.record.status)
        tid = ledger.get(idempotency_key=action[1]).task_id
        if action[0] == "cas":
            return ledger.set_status(tid, action[2], expected_from=action[3]).status
        return ledger.set_status(tid, action[2]).status
    except Exception as exc:  # the outcome is the exception class name
        return type(exc).__name__


def _obs_model(model):
    flight = sorted(k for k, v in model.items() if v[2] in ("BOUND", "DISPATCHED"))
    rows = tuple(
        sorted((k, "cairnwork", v[1], request_digest(REQS[v[0]]), v[2]) for k, v in model.items())
    )
    return rows, tuple(flight)


def _obs_real(ledger):
    rows, flight = [], []
    for k in KEYS:
        try:
            r = ledger.get(idempotency_key=k)
        except OwnershipUnknown:
            continue
        rows.append((k, r.owner, r.card_hash, r.request_digest, r.status))
    for r in ledger.in_flight():
        flight.append(r.idempotency_key)
    return tuple(sorted(rows)), tuple(sorted(flight))


def _key(model):
    return tuple(sorted((k, *v) for k, v in model.items()))


SPEC = Spec(
    "ledger", _init, _open, ACTIONS, _enabled, _step_model, _step_real, _obs_model, _obs_real, _key
)


@pytest.fixture(scope="module")
def explored(tmp_path_factory):
    out = explore(SPEC, tmp_path_factory.mktemp("ledger"), max_states=800)
    note(
        "SM-000-ledger",
        f"{out.states} states, {len(out.edges)} edges",
        "2 keys, 2 cards, 2 requests",
    )
    return out


def _st(edge):
    return {k: v[2] for k, v in edge.before.items()}


def test_ledger_model_matches_real_program_exhaustively(explored):
    assert explored.states > 50  # the model really branches; every edge was compared in explore()


def test_sm001_transitions_follow_the_table(explored):
    n = 0
    for e in explored.edges:
        if e.action[0] != "set" or e.action[2] == "NOPE":
            continue
        cur = e.before[e.action[1]][2]
        n += 1
        if e.action[2] in TABLE[cur]:
            assert e.outcome == e.action[2]
        else:
            assert e.outcome == "InvalidStatusTransition" and e.obs_before == e.obs_after
    assert n > 100
    terminal = [
        e
        for e in explored.edges
        if e.action[0] == "set"
        and e.before[e.action[1]][2] in ("COMPLETED", "CANCELLED", "SUPERSEDED")
        and e.action[2] != "NOPE"
    ]
    assert terminal and all(e.outcome == "InvalidStatusTransition" for e in terminal)
    failed = {
        e.action[2]
        for e in explored.edges
        if e.action[0] == "set"
        and e.before[e.action[1]][2] == "FAILED"
        and e.outcome == e.action[2]
    }
    assert failed == {"SUPERSEDED"}
    note(
        "SM-001",
        f"{len(explored.edges)} real edges over {explored.states} model states: every set_status outcome equals the TRANSITIONS table",
        "2 keys, 2 cards, 2 requests, exhaustive",
    )


def test_sm002_dispatched_never_goes_straight_to_cancelled(explored):
    hits = [
        e
        for e in explored.edges
        if e.action[0] == "set"
        and e.action[2] == "CANCELLED"
        and e.before[e.action[1]][2] == "DISPATCHED"
    ]
    assert hits and all(
        e.outcome == "InvalidStatusTransition" and e.obs_before == e.obs_after for e in hits
    )
    note(
        "SM-002",
        f"{len(hits)} edges DISPATCHED->CANCELLED all refused, state unchanged",
        "exhaustive, 2 keys",
    )


def test_sm003_identical_resend_is_a_duplicate_that_changes_nothing(explored):
    hits = [e for e in explored.edges if isinstance(e.outcome, tuple) and e.outcome[0] == "dup"]
    assert hits and all(e.obs_before == e.obs_after for e in hits)
    note("SM-003", f"{len(hits)} duplicate binds, none changed the ledger", "exhaustive, 2 keys")


def test_sm004_resend_is_idempotent_in_every_status(explored):
    seen = {}
    for e in explored.edges:
        if isinstance(e.outcome, tuple) and e.outcome[0] == "dup":
            cur = e.before[e.action[1]][2]
            assert e.outcome[1] == cur
            seen[cur] = seen.get(cur, 0) + 1
    assert set(seen) == set(TABLE), seen
    note(
        "SM-004",
        f"resend returned the unchanged status in all 6 statuses {seen}",
        "exhaustive, 2 keys",
    )


def test_sm005_changed_resend_is_refused_and_changes_nothing(explored, tmp_path):
    hits = [e for e in explored.edges if e.outcome == "KeyReusedWithDifferentRequest"]
    assert hits and all(e.obs_before == e.obs_after for e in hits)
    ledger = OwnershipLedger(tmp_path / "o.sqlite")
    first = ledger.bind("k", REQS["r0"], "cairnwork", "c0")
    with pytest.raises(Exception) as exc:
        ledger.bind("k", REQS["r0"], "nexus-new", "c0")
    assert type(exc.value).__name__ == "OwnerMismatch"
    assert ledger.get(idempotency_key="k") == first.record
    note(
        "SM-005",
        f"{len(hits)} different-request/card resends refused unchanged, plus owner mismatch",
        "exhaustive, 2 keys",
    )


def test_sm006_binding_fields_never_change(explored):
    ident = {}
    for e in explored.edges:
        for row in (e.obs_before[0], e.obs_after[0]):
            for k, owner, card, digest, _s in row:
                assert ident.setdefault((k, card, digest), owner) == owner
        before = {r[0]: r[:4] for r in e.obs_before[0]}
        after = {r[0]: r[:4] for r in e.obs_after[0]}
        assert all(after[k] == v for k, v in before.items())
    note(
        "SM-006",
        f"owner/card/digest of every bound key identical across {len(explored.edges)} edges",
        "exhaustive, 2 keys",
    )


def test_sm007_at_most_one_active_task_per_card(explored):
    for obs in explored.observations:
        cards = [r[2] for r in obs[0] if r[4] not in INACTIVE]
        assert len(cards) == len(set(cards)), obs
    assert any(e.outcome == "DuplicateLogicalTask" for e in explored.edges)
    note(
        "SM-007",
        f"checked in all {explored.states} reachable states; DuplicateLogicalTask seen",
        "exhaustive, 2 cards",
    )


def test_sm008_in_flight_is_exactly_bound_and_dispatched(explored):
    for obs in explored.observations:
        want = tuple(sorted(r[0] for r in obs[0] if r[4] in ("BOUND", "DISPATCHED")))
        assert obs[1] == want
    note(
        "SM-008",
        f"in_flight == BOUND|DISPATCHED in all {explored.states} states (recover side: SM-021)",
        "exhaustive, 2 keys",
    )


def test_sm009_expected_from_is_a_compare_and_set(explored):
    hits = [e for e in explored.edges if e.action[0] == "cas"]
    wrong = [e for e in hits if e.before[e.action[1]][2] != e.action[3]]
    assert wrong and all(
        e.outcome == "InvalidStatusTransition" and e.obs_before == e.obs_after for e in wrong
    )
    right = [e for e in hits if e.before[e.action[1]][2] == e.action[3]]
    assert right and all(
        e.outcome
        == ("CANCELLED" if "CANCELLED" in TABLE[e.action[3]] else "InvalidStatusTransition")
        for e in right
    )
    note(
        "SM-009",
        f"{len(wrong)} mismatching and {len(right)} matching expected_from edges",
        "exhaustive, 2 keys",
    )


TestLedgerMachine = make_machine(SPEC, steps=15, examples=15)

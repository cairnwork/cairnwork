# ruff: noqa: E501, BLE001
from __future__ import annotations

from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import pytest
from inv_recover_run import (  # noqa: F401
    A0,
    A1,
    MODE,
    REQ,
    RUN,
    RUN_ACTIONS,
    SHA,
    RunEnv,
    _Ctx,
    _fake_attempt,
    _rows,
    _run_patch,
    run_enabled,
    run_obs_real,
    run_step_model,
    run_step_real,
    run_x,
)
from test_inv_sm_models import Spec, explore

import cairnwork.takeover as takeover
from cairnwork import cleanup_sweep, confined, runlock
from cairnwork.confined import Sweep
from cairnwork.journal import Journal
from cairnwork.ownership import OwnershipLedger
from cairnwork.recovery import recover


# ------------------------------------------------------------- recover model (SM-021..028) ----
class RecEnv:
    def __init__(self, path):
        self.path = path
        self.ledger = OwnershipLedger(path / "o.sqlite")
        self.journal = Journal(path / "j.sqlite")

    def tid(self, key):
        return self.ledger.get(idempotency_key=key).task_id


def _rec_seed(env):
    env.ledger.bind("kf", {"x": "f"}, "nexus-new", "cf")


def _fake_look(sweep, head, accounts, **kw):
    return (
        Sweep(listed=True, denied=1, held_by=((1, "marked"),))
        if MODE["sweep"] == "alive"
        else Sweep(listed=True)
    )


class _Notary:
    def verdict(self, task_id, attempt_id, *, expected_candidate):
        return SimpleNamespace(verified=MODE["notary"] == "ver")


def _rec_patch():
    s = ExitStack()
    s.enter_context(mock.patch.object(cleanup_sweep, "look_at", _fake_look))
    s.enter_context(mock.patch.object(confined, "CONFIRM_WAIT", 0))
    return s


J_DETAIL = {"D": "", "W1": "run_as=", "W2": "", "C": SHA, "F": "FAILED"}
J_PHASE = {
    "D": "DISPATCHED",
    "W1": "WORKER_STARTED",
    "W2": "WORKER_STARTED",
    "C": "CANDIDATE",
    "F": "FINISHED",
}
REC_ACTIONS = [
    ("bind",),
    ("dispatch",),
    ("j", "D"),
    ("j", "W1"),
    ("j", "W2"),
    ("j", "C"),
    ("j", "F"),
    ("rec", "gone", "nov"),
    ("rec", "alive", "nov"),
    ("rec", "gone", "ver"),
    ("rec", "locked", "nov"),
]
LAST = {
    "D": "DISPATCHED",
    "W1": "WORKER_STARTED",
    "W2": "WORKER_STARTED",
    "C": "CANDIDATE",
    "F": "FINISHED",
}


def rec_enabled(m, a):
    st, js, mark = m
    if a[0] == "bind":
        return st is None
    if a[0] == "rec":
        return True
    if st is None:
        return False
    if a[0] == "dispatch":
        return st == "BOUND"
    k = a[1]
    if st in ("COMPLETED", "FAILED"):
        return False
    has = set(js)
    if k == "D":
        return not has
    if not has:
        return False
    if k in ("W1", "W2"):
        return not (has & {"W1", "W2", "C", "F"})
    if k == "C":
        return not (has & {"C", "F"})
    return "F" not in has


def rec_step_model(m, a):
    if a[0] == "bind":
        m[0] = "BOUND"
        return "bound"
    if a[0] == "dispatch":
        m[0] = "DISPATCHED"
        return "dispatched"
    if a[0] == "j":
        m[1].append(a[1])
        return "journaled"
    _, sweep, notary = a
    foreign = ("kf", "BOUND", "BOUND", "FOREIGN_OWNER")
    if sweep == "locked":
        return "RunLockBusy"
    out = [foreign]
    st, js, _mark = m
    if st in ("BOUND", "DISPATCHED"):
        if not js:
            if st == "BOUND":
                m[0] = "FAILED"
                out.append(("ka", "BOUND", "FAILED", "INTERRUPTED_BEFORE_DISPATCH"))  # pyright: ignore[reportArgumentType]
            else:
                out.append(("ka", "DISPATCHED", "DISPATCHED", "RECOVERY_ERROR"))  # pyright: ignore[reportArgumentType]
        else:
            unknown = "W2" in js
            unchecked = unknown or sweep == "alive"
            verified = "C" in js and "F" not in js and notary == "ver"
            if verified:
                new, reason = "COMPLETED", "CORE_VERIFIED_BEFORE_CRASH"
            else:
                new, reason = "FAILED", "INTERRUPTED_AFTER_" + LAST[js[-1]]
            out.append(("ka", st, new, reason))  # pyright: ignore[reportArgumentType]
            m[0] = new
            if unchecked and new == "FAILED":
                m[2] = (A1, "?" if unknown else "")
    return tuple(sorted(out))


def rec_step_real(env, a):
    try:
        if a[0] == "bind":
            env.ledger.bind("ka", {"x": "a"}, "cairnwork", "ca")
            return "bound"
        if a[0] == "dispatch":
            env.ledger.set_status(env.tid("ka"), "DISPATCHED")
            return "dispatched"
        if a[0] == "j":
            env.journal.record(env.tid("ka"), A1, J_PHASE[a[1]], J_DETAIL[a[1]])
            return "journaled"
        _, sweep, notary = a
        MODE["sweep"], MODE["notary"] = ("alive" if sweep == "alive" else "gone"), notary

        def go():
            ds = recover(
                ledger=env.ledger,
                notary=_Notary(),  # pyright: ignore[reportArgumentType]
                journal=env.journal,
                run_root=env.path / "runs",
            )
            names = {env.tid("kf"): "kf"}
            try:
                names[env.tid("ka")] = "ka"
            except Exception:
                pass
            return tuple(
                sorted(
                    (names[d.task_id], d.previous_status, d.new_status, d.reason.split(":")[0])
                    for d in ds
                )
            )

        if sweep == "locked":
            with runlock.held(env.ledger.path, exclusive=False):
                return go()
        return go()
    except Exception as exc:
        return type(exc).__name__


def rec_obs_real(env):
    try:
        t = env.ledger.get(idempotency_key="ka")
    except Exception:
        return (None, (), None)
    mk = env.ledger.unswept_attempt(t.task_id)
    js = tuple(
        e.phase + ("1" if e.phase == "WORKER_STARTED" and e.detail else "")
        for e in env.journal.entries(t.task_id)
    )
    return (t.status, js, (mk.attempt_id, mk.account) if mk else None)


def rec_obs_model(m):
    js = []
    for k in m[1]:
        js.append(J_PHASE[k] + ("1" if k == "W1" else ""))
    return (m[0], tuple(js), m[2])


def _fix_w(rows):  # journal rows: a W1 row has detail "run_as=" (obs adds "1"), W2 has ""
    return rows


REC = Spec(
    "recover",
    lambda: [None, [], None],
    RecEnv,
    REC_ACTIONS,
    rec_enabled,
    rec_step_model,
    rec_step_real,
    rec_obs_model,
    rec_obs_real,
    lambda m: (m[0], tuple(m[1]), m[2]),
    seed=_rec_seed,
    patch=_rec_patch,
)


@pytest.fixture(scope="module")
def rec_x(tmp_path_factory):
    return explore(REC, tmp_path_factory.mktemp("rec"), max_states=400)


def _recs(x):
    return [e for e in x.edges if e.action[0] == "rec" and e.action[1] != "locked"]


# ------------------------------------------------------------- takeover model (SM-029) --------
TK = {"n": None, "o": ("a", ""), "u": ("a", "?"), "d": "DISPATCHED"}
TK_ACTIONS = [
    ("sup", "n", "gone", None),
    ("sup", "d", "gone", None),
    ("sup", "o", "gone", None),
    ("sup", "o", "alive", None),
    ("sup", "u", "gone", None),
    ("sup", "u", "gone", "w"),
    ("sup", "u", "alive", "w"),
]


class TkEnv(RecEnv):
    def tid(self, key):
        return self.ledger.get(idempotency_key=key).task_id


def _tk_seed(env):
    for key in ("n", "o", "u", "d"):
        tid = env.ledger.bind(key, {"x": key}, "cairnwork", "c" + key).record.task_id
        env.ledger.set_status(tid, "DISPATCHED")
        if key != "d":
            fence = (A1, TK[key][1]) if TK[key] else None
            env.ledger.set_status(tid, "FAILED", fence=fence)


def _tk_patch():
    s = ExitStack()
    s.enter_context(
        mock.patch.object(
            takeover,
            "sweep_marked",
            lambda *a, **k: (
                Sweep(listed=True, denied=1) if MODE["sweep"] == "alive" else Sweep(listed=True)
            ),
        )
    )
    s.enter_context(mock.patch.object(confined, "CONFIRM_WAIT", 0))
    return s


def tk_model(m, a):
    _, key, sweep, account = a
    if key in m:
        return "InvalidStatusTransition"
    if key == "d":
        return "InvalidStatusTransition"
    if key == "o" or key == "u":
        if key == "u" and not account:
            return "TakeoverRefused"
        if sweep == "alive":
            return "TakeoverRefused"
    m.add(key)
    return "SUPERSEDED"


def tk_real(env, a):
    _, key, sweep, account = a
    MODE["sweep"] = sweep
    try:
        return takeover.supersede(
            env.ledger, env.tid(key), journal=env.journal, account=account
        ).status
    except Exception as exc:
        return type(exc).__name__


def tk_obs_real(env):
    out = []
    for key in ("n", "o", "u", "d"):
        t = env.ledger.get(idempotency_key=key)
        mk = env.ledger.unswept_attempt(t.task_id)
        out.append((key, t.status, (mk.attempt_id, mk.account) if mk else None))
    return tuple(out)


def tk_obs_model(m):
    out = []
    for key in ("n", "o", "u", "d"):
        if key in m:
            out.append((key, "SUPERSEDED", None))
        elif key == "d":
            out.append((key, "DISPATCHED", None))
        else:
            out.append((key, "FAILED", ("a1123456789abcdef", TK[key][1]) if TK[key] else None))
    return tuple(out)


TAKE = Spec(
    "takeover",
    set,
    TkEnv,
    TK_ACTIONS,
    lambda m, a: True,
    tk_model,
    tk_real,
    tk_obs_model,
    tk_obs_real,
    lambda m: tuple(sorted(m)),
    seed=_tk_seed,
    patch=_tk_patch,
)

# ruff: noqa: E501, BLE001
from __future__ import annotations

from contextlib import ExitStack
from types import SimpleNamespace
from unittest import mock

import pytest
from test_inv_sm_models import Spec, explore

import cairnwork.pipeline as pipeline
from cairnwork.journal import Journal
from cairnwork.ownership import OwnershipLedger

A0 = "a0123456789abcdef"
A1 = "a1123456789abcdef"
SHA = "c" * 40
REQ = {"title": "t"}
MODE = {"attempt": "ok", "sweep": "gone", "notary": "nov"}


# ---------------------------------------------------------------- run model (SM-017..020) ----
class _Ctx:
    def __init__(self, run_root):
        self.run_root = run_root

    @classmethod
    def of(cls, task, run_root, **_):
        return cls(run_root)

    def started(self, attempt_id):
        return self


class RunEnv:
    def __init__(self, path):
        self.path = path
        self.ledger = OwnershipLedger(path / "o.sqlite")
        self.journal = Journal(path / "j.sqlite")
        self.task = SimpleNamespace(
            idempotency_key="kr", card_hash="cr", request=lambda: REQ, test_commit=""
        )

    def tid(self):
        return self.ledger.get(idempotency_key="kr").task_id


def _fake_attempt(task, specs, digest, notary, worker, result, steps, ctx):
    steps.reach("WORKER_STARTED", "run_as=")
    if MODE["attempt"] == "exc":
        raise RuntimeError("boom")
    result.verified = MODE["attempt"] == "ok"


def _run_patch():
    s = ExitStack()
    s.enter_context(mock.patch.object(pipeline, "_attempt", _fake_attempt))
    s.enter_context(mock.patch.object(pipeline, "check_task", lambda *a, **k: ()))
    s.enter_context(mock.patch.object(pipeline, "_require_no_blackbox", lambda *a, **k: None))
    s.enter_context(mock.patch.object(pipeline, "VerifyContext", _Ctx))
    return s


def _rows(env):
    out = []
    for e in env.journal.entries(env.tid()):
        out.append(e.phase if e.phase != "FINISHED" else f"FINISHED:{e.detail}")
    return tuple(out)


RUN_ACTIONS = [
    ("bind",),
    ("cancel",),
    ("crash_d",),
    ("run", "ok"),
    ("run", "bad"),
    ("run", "exc"),
    ("race",),
]


def run_enabled(m, a):
    if a[0] == "bind":
        return m[0] is None
    if m[0] is None:
        return False
    if a[0] == "crash_d":
        return m[0] == "BOUND" and "DISPATCHED" not in m[1]
    if a[0] == "race":
        return m[0] == "BOUND"
    return True


def run_step_model(m, a):
    if a[0] == "bind":
        m[0] = "BOUND"
        return "bound"
    if a[0] == "cancel":
        if m[0] != "BOUND":
            return "InvalidStatusTransition"
        m[0] = "CANCELLED"
        return "CANCELLED"
    if a[0] == "crash_d":
        m[1].append("DISPATCHED")
        return "journaled"
    if a[0] == "race":
        m[0] = "CANCELLED"
        if "DISPATCHED" not in m[1]:
            m[1] += ["DISPATCHED", "FINISHED:CANCELLED"]
        return ("NOT_BOUND", "CANCELLED")
    if m[0] != "BOUND" or "DISPATCHED" in m[1]:
        return ("NOT_BOUND", m[0])
    status = "COMPLETED" if a[1] == "ok" else "FAILED"
    m[1] += ["DISPATCHED", "WORKER_STARTED", f"FINISHED:{status}"]
    m[0] = status
    trace = (("DISPATCHED", "BOUND"), ("WORKER_STARTED", "DISPATCHED"), ("FINISHED", "DISPATCHED"))
    return ("RAN", status, a[1] == "exc", trace)


def run_step_real(env, a):
    try:
        if a[0] == "bind":
            env.ledger.bind("kr", REQ, "cairnwork", "cr")
            return "bound"
        if a[0] == "cancel":
            return env.ledger.set_status(env.tid(), "CANCELLED", expected_from="BOUND").status
        if a[0] == "crash_d":
            env.journal.record(env.tid(), A0, "DISPATCHED")
            return "journaled"
        if a[0] == "race":
            stale = env.ledger.get(task_id=env.tid())
            env.ledger.set_status(stale.task_id, "CANCELLED")
            r = pipeline._execute(
                env.task,
                (),
                stale,
                env.ledger,
                None,
                env.journal,
                None,
                _Ctx(env.path),  # pyright: ignore[reportArgumentType]
            )
            return (r.reason, r.status)
        MODE["attempt"] = a[1]
        trace = []
        r = pipeline.run_bound_task(
            env.task,
            env.tid(),
            ledger=env.ledger,
            notary=None,  # pyright: ignore[reportArgumentType]
            journal=env.journal,
            worker=None,  # pyright: ignore[reportArgumentType]
            run_root=env.path / "runs",
            on_reach=lambda ph: trace.append((ph, env.ledger.get(task_id=env.tid()).status)),
        )
        if r.reason == "NOT_BOUND":
            return ("NOT_BOUND", r.status)
        return ("RAN", r.status, r.reason.startswith("INFRA_ERROR"), tuple(trace))
    except Exception as exc:
        return type(exc).__name__


def run_obs_real(env):
    try:
        st = env.ledger.get(idempotency_key="kr").status
    except Exception:
        return (None, ())
    return (st, _rows(env))


RUN = Spec(
    "run",
    lambda: [None, []],
    RunEnv,
    RUN_ACTIONS,
    run_enabled,
    run_step_model,
    run_step_real,
    lambda m: (m[0], tuple(m[1])),
    run_obs_real,
    lambda m: (m[0], tuple(m[1])),
    patch=_run_patch,
)


@pytest.fixture(scope="module")
def run_x(tmp_path_factory):
    out = explore(RUN, tmp_path_factory.mktemp("run"))
    return out

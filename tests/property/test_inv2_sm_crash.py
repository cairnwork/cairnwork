# ruff: noqa: E501, BLE001
"""inv2 sm: intake + runner + recovery with a crash after every durable write (SM2-001..006,
and SM-001/008/013/021/023 re-checked under crashes).

Model: models/inv2_sm/Lifecycle.tla, transcribed in inv2_sm_lifecycle.py. TLC explores it
(INV2_PROVE=1, test_tlc_lifecycle); the Python BFS must find the same number of distinct states
(3713 for MaxCrash=3, MaxSubmit=3), which binds the transcription to the .tla.

Conformance: every scenario runs the REAL Intake.submit, pipeline.run_bound_task and
recovery.recover on a temp state directory. A counter wraps each durable write point (the list
in Lifecycle.tla's header, file:line) and raises _Crash (a BaseException, so no ``except
Exception`` in src swallows it, exactly as a killed process skips every later line) right after
the k-th write; "partial" leaves a cut-short request file, as a crash inside store_request's
write would. The stores are then reopened from disk (new objects) and the real recovery runs;
a second crash can hit after the first recovery write. The model is stepped along the same
labels; after every macro step the real state (ledger status, bound request readable, orphan
request files, journal rows, notary, unswept mark) must equal the model's, and the model's
invariants must hold on it.
Doubles: the worker attempt (writes WORKER_STARTED, CANDIDATE, VERIFYING, NOTARIZING journal rows
and a notary verdict file), the process sweep (gone/alive), the spawn (ok/OSError).
"""

from __future__ import annotations

import itertools
import json
import os
import shutil
import subprocess
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from inv2_sm_lifecycle import INIT, WRITES, bfs, invariants, no_proc, successors, trans_ok
from inv_intake_common import IntakeEnv, _payload, _repo
from inv_recover_run import _Ctx

import cairnwork.intake as intake_module
import cairnwork.intake_request as intake_request
import cairnwork.pipeline as pipeline
import cairnwork.takeover as takeover
from cairnwork import cleanup_sweep, confined
from cairnwork.confined import Sweep
from cairnwork.intake import IntakeRefused
from cairnwork.journal import Journal
from cairnwork.ownership import OwnershipLedger, OwnershipUnknown
from cairnwork.recovery import recover

PROVE = os.environ.get("INV2_PROVE") == "1"
HERE = Path(__file__).parent
KEY = "k1"
SHA = "c" * 40
PH = {"DISPATCHED": "D", "WORKER_STARTED": "W", "CANDIDATE": "C", "VERIFYING": "V", "NOTARIZING": "N"}
TLC_LIFECYCLE_STATES = 3713  # TLC 2.13 (tla2tools 1.5.7), MaxCrash=3, MaxSubmit=3; results/sm/Lifecycle.tlc.txt


class _Crash(BaseException):
    """The process dies here."""


class Counter:
    def __init__(self, k=None):
        self.partial = k == "partial"
        self.k = 1 if self.partial else k  # crash right after the k-th counted write
        self.n = 0

    def hit(self) -> bool:
        if self.k is None:
            return False
        self.n += 1
        if self.n == self.k:
            self.k = None
            return True
        return False


class Arm:
    c = Counter()
    mode = {"attempt": "ok", "sweep": "gone", "tk": "gone", "spawn": "ok"}
    notary: Path | None = None

    @classmethod
    def hit(cls):
        if cls.c.hit():
            raise _Crash


class _Notary:
    def verdict(self, task_id, attempt_id, *, expected_candidate):
        assert Arm.notary is not None
        if not Arm.notary.exists():
            return None
        return SimpleNamespace(verified=Arm.notary.read_text() == "ver")


def _attempt(task, specs, digest, notary, worker, result, steps, ctx):
    steps.reach("WORKER_STARTED", "run_as=")
    if Arm.mode["attempt"] == "exc":
        raise RuntimeError("worker infrastructure")
    steps.reach("CANDIDATE", SHA)
    steps.reach("VERIFYING")
    steps.reach("NOTARIZING")
    v = "nov" if Arm.mode["attempt"] == "bad" else "ver"
    assert Arm.notary is not None
    Arm.notary.write_text(v)  # notary.py:273 (the Core verdict INSERT), a double here
    Arm.hit()
    if Arm.mode["attempt"] == "post":
        raise RuntimeError("after the verdict")
    result.verified = v == "ver"


def _patches():
    s = ExitStack()
    real_store, real_drop = intake_request.store_request, intake_request._drop
    real_bind, real_set = OwnershipLedger.bind, OwnershipLedger.set_status
    real_record = Journal.record

    def store(requests, task_id, payload):
        if Arm.c.partial and Arm.c.k is not None:
            (requests / f"{task_id}.json").write_bytes(json.dumps(payload).encode()[:7])
            Arm.c.partial, Arm.c.k = False, None
            raise _Crash
        real_store(requests, task_id, payload)
        Arm.hit()

    def drop(requests, task_id):
        real_drop(requests, task_id)
        Arm.hit()

    def bind(self, *a, **k):
        out = real_bind(self, *a, **k)
        if not out.duplicate:
            Arm.hit()
        return out

    def set_status(self, *a, **k):
        out = real_set(self, *a, **k)
        Arm.hit()
        return out

    def record(self, *a, **k):
        out = real_record(self, *a, **k)
        Arm.hit()
        return out

    def spawn(argv, **kw):  # the runner log was created O_EXCL just before (intake.py:311)
        if Arm.mode["spawn"] == "err":
            Arm.hit()
            raise OSError("spawn failed")
        Arm.hit()

    def look(*a, **k):
        return Sweep(listed=True, denied=1, held_by=((1, "x"),)) if Arm.mode["sweep"] == "alive" else Sweep(listed=True)

    def swept(*a, **k):
        return Sweep(listed=True, denied=1) if Arm.mode["tk"] == "alive" else Sweep(listed=True)

    s.enter_context(mock.patch.object(intake_request, "store_request", store))
    s.enter_context(mock.patch.object(intake_request, "_drop", drop))
    s.enter_context(mock.patch.object(OwnershipLedger, "bind", bind))
    s.enter_context(mock.patch.object(OwnershipLedger, "set_status", set_status))
    s.enter_context(mock.patch.object(Journal, "record", record))
    s.enter_context(mock.patch.object(intake_module, "_spawn", spawn))
    s.enter_context(mock.patch.object(pipeline, "_attempt", _attempt))
    s.enter_context(mock.patch.object(pipeline, "check_task", lambda *a, **k: ()))
    s.enter_context(mock.patch.object(pipeline, "_require_no_blackbox", lambda *a, **k: None))
    s.enter_context(mock.patch.object(pipeline, "VerifyContext", _Ctx))
    s.enter_context(mock.patch.object(cleanup_sweep, "look_at", look))
    s.enter_context(mock.patch.object(confined, "CONFIRM_WAIT", 0))
    s.enter_context(mock.patch.object(takeover, "sweep_marked", swept))
    return s


# ------------------------------------------------------------------ real side ----------------
class Real:
    def __init__(self, path: Path):
        self.path = path
        self.env = IntakeEnv(path)  # a fresh Intake on path/state (config.json, no base check)
        self.env.intake.set_accepting(True)
        Arm.notary = path / "notary.txt"

    @property
    def it(self):
        return intake_module.Intake(self.path / "state")  # reopened from disk every time

    def tid(self):
        try:
            return self.it.ledger.get(idempotency_key=KEY).task_id
        except OwnershipUnknown:
            return None

    def submit(self):
        try:
            self.it.submit(_payload(_repo(), KEY))
        except (_Crash, OSError):
            pass

    def run(self):
        it, tid = self.it, self.tid()
        try:
            pipeline.run_bound_task(
                it.load_request(tid), tid, ledger=it.ledger, notary=_Notary(),  # pyright: ignore[reportArgumentType]
                journal=it.journal, worker=None, run_root=it.run_root,  # pyright: ignore[reportArgumentType]
            )  # fmt: skip
        except _Crash:
            pass

    def cancel(self):
        if self.tid() is None:
            return
        try:
            self.it.cancel(self.tid())
        except IntakeRefused:
            pass

    def supersede(self):
        if self.tid() is None:
            return
        try:
            self.it.supersede(self.tid())
        except (IntakeRefused, takeover.TakeoverRefused):
            pass

    def recover(self):
        it = self.it
        try:
            recover(ledger=it.ledger, notary=_Notary(), journal=it.journal, run_root=it.run_root)  # pyright: ignore[reportArgumentType]
        except _Crash:
            pass

    def obs(self):
        it, tid = self.it, self.tid()
        req = self.path / "state" / "requests"
        names = {p.name for p in req.glob("*")} if req.exists() else set()
        if tid is None:
            st, whole, jr, mark = "NONE", "none", (), False
        else:
            st = it.ledger.get(task_id=tid).status
            try:
                intake_request.read_request(req, tid)
                whole = "whole"
            except Exception:
                whole = "none"
            jr = tuple(
                PH.get(e.phase) or {"COMPLETED": "FC", "FAILED": "FF"}.get(e.detail, "FX")
                for e in it.journal.entries(tid)
            )
            mark = it.ledger.unswept_attempt(tid) is not None
        orphan = bool(names - {f"{tid}.json"})
        nv = Arm.notary.read_text() if Arm.notary and Arm.notary.exists() else "none"
        return (st, whole, orphan, jr, nv, mark)


# ------------------------------------------------------------------ model side ---------------
class Model:
    def __init__(self):
        self.s = INIT
        self.trail = []

    def take(self, label):
        for lab, t in successors(self.s, 99, 99):
            if lab == label:
                assert trans_ok(self.s, t)
                self.trail.append(label)
                self.s = t
                return True
        return False

    def proc(self, pick, c: Counter):
        """Step the live process with the labels ``pick`` chooses until it ends or crashes."""
        while not no_proc(self.s):
            if c.partial and c.k is not None and self.s.pc == "IStore":
                c.partial, c.k = False, None
                assert self.take("Crash")
                return
            labels = [lab for lab, _ in successors(self.s, 99, 99)]
            label = pick(self.s, labels)
            assert self.take(label), (label, labels)
            if label.split(":")[0] in WRITES and c.hit():
                if not no_proc(self.s):
                    assert self.take("Crash")
                return

    def obs(self):
        s = self.s
        return (s.st, s.reqB, s.orphan, s.jr, s.nv, s.mark)


def _picker(spawn, attempt, sweep):
    rn = {"ok": "RN:ver:COMPLETED", "bad": "RN:nov:FAILED", "post": "RN:ver:FAILED"}

    def pick(s, labels):
        pc = s.pc
        if pc == "ISpawn":
            return "ISpawnOk" if spawn == "ok" else "ISpawnErr"
        if pc == "RW":
            return "RW:exc" if attempt == "exc" else "RW"
        if pc == "RN":
            return rn[attempt]
        if pc == "VSettle":
            return f"VSettle:{sweep}" if f"VSettle:{sweep}" in labels else "VSettle"
        return pc  # every other process step has the pc's name as its only label

    return pick


def scenario(tmp: Path, spawn, attempt, k, post, sweep, rk):
    """One run; returns the trail. k: int, 'partial' or None; rk: crash after recovery write rk."""
    real, model = Real(tmp), Model()
    pick = _picker(spawn, attempt, sweep)

    def check(where):
        got, want = real.obs(), model.obs()
        assert got == want, f"{where}: trail {model.trail}: program {got} model {want}"
        assert invariants(model.s) == [], (where, model.trail, invariants(model.s))

    Arm.mode.update(attempt=attempt, sweep=sweep, spawn=spawn, tk="gone")
    # 1. submit and (if spawned) run, crash after write k (one count over both processes)
    Arm.c, mc = Counter(k), Counter(k)
    assert model.take("Submit")
    model.proc(pick, mc)
    real.submit()
    if "RRead" in model.trail:
        real.run()
    check("after the crash")
    # 2. what a client may do before any recovery
    Arm.c = Counter()
    if post == "cancel":
        real.cancel()
        model.take("Cancel")
    elif post == "supersede":
        real.supersede()
        model.take("Supersede:gone")
    elif post == "resubmit":
        Arm.mode.update(spawn="ok", attempt="ok")
        n0 = len(model.trail)
        assert model.take("Submit")
        model.proc(_picker("ok", "ok", sweep), Counter())
        real.submit()
        if "RRead" in model.trail[n0:]:
            real.run()
        Arm.mode.update(spawn=spawn, attempt=attempt)
    check(f"after {post}")
    # 3. recovery, a crash after its write rk, then recovery again (no crash)
    for crash_at in (rk, None):
        Arm.c = Counter(crash_at)
        real.recover()
        if model.take("RecStart"):
            model.proc(pick, Counter(crash_at))
        check(f"after recovery (crash at {crash_at})")
    # 4. takeover while the sweep says alive (refused when marked); then a resubmit of the key
    Arm.c, Arm.mode["tk"] = Counter(), "alive"
    real.supersede()
    model.take("Supersede:alive")
    check("after supersede(alive)")
    Arm.mode.update(spawn="ok", attempt="ok")
    n0 = len(model.trail)
    assert model.take("Submit")
    model.proc(_picker("ok", "ok", sweep), Counter())
    real.submit()
    if "RRead" in model.trail[n0:]:
        real.run()
    check("after the final resubmit")
    return model.trail


# ------------------------------------------------------------------ tests --------------------
PATHS = [("ok", "ok"), ("ok", "bad"), ("ok", "exc"), ("ok", "post"), ("err", "ok")]


def _writes(spawn, attempt):
    m = Model()
    m.take("Submit")
    m.proc(_picker(spawn, attempt, "gone"), Counter())
    return sum(1 for lab in m.trail if lab.split(":")[0] in WRITES)


def _scenarios(full: bool):
    posts = ("none", "cancel", "supersede", "resubmit") if full else ("none",)
    sweeps = ("gone", "alive") if full else ("alive",)
    for spawn, attempt in PATHS:
        ks = [None, "partial", *range(1, _writes(spawn, attempt) + 1)]
        for k, post, sweep, rk in itertools.product(ks, posts, sweeps, (None, 1)):
            # default (<=60s): every crash point once, recovery crash only on the main path
            if full or rk is None or (spawn, attempt) == ("ok", "ok") and k == 3:
                yield spawn, attempt, k, post, sweep, rk


def _note(name, data):
    out = os.environ.get("INV2_SM_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / f"{name}.json").write_text(json.dumps(data, indent=1, sort_keys=True))


def test_model_bfs_matches_tlc_and_keeps_invariants():
    n, edges, bad = bfs(3, 3)
    assert bad == [], bad[:3]
    assert n == TLC_LIFECYCLE_STATES, n
    _note("lifecycle_bfs", {"states": n, "edges": edges, "max_crash": 3, "max_submit": 3})


def _mutant(kind):
    def succ(s, mc, ms):
        out = []
        for lab, t in successors(s, mc, ms):
            if kind == "ledger_first" and lab == "RJD" and t.pc == "RLD":
                t = t._replace(st="DISPATCHED", jr=s.jr, pc="RW")  # ledger moved, journal row lost
            if kind == "complete_unverified" and lab == "VSettle:gone":
                t = t._replace(st="COMPLETED")
            if kind == "bind_before_store" and lab == "Submit":
                t = t._replace(pc="IBind")  # bind with no request on disk
                if s.st == "NONE":
                    t = t._replace(st="BOUND", pc="ISpawn")
            if kind == "no_recover_bound" and lab == "VSettle" and s.st == "BOUND" and not s.jr:
                t = t._replace(st="BOUND")
            if kind == "fence_on_supersede" and lab.startswith("Supersede"):
                t = t._replace(mark=s.mark)
            out.append((lab, t))
        return out

    return succ


@pytest.mark.parametrize(
    "kind,inv",
    [
        ("ledger_first", "SM2-002"),
        ("complete_unverified", "SM2-003"),
        ("bind_before_store", "SM2-001"),
        ("no_recover_bound", "SM2-006"),
        ("fence_on_supersede", "SM2-005"),
    ],
)
def test_invariants_are_not_vacuous(kind, inv):
    """Each invariant catches a one-line bug in the model (mutation of the transcription)."""
    _, _, bad = bfs(3, 3, succ=_mutant(kind))
    assert any(b[0].startswith(inv) for b in bad), (kind, {b[0] for b in bad})


def _git_ok():
    return shutil.which("git") and subprocess.run(["git", "--version"], capture_output=True).returncode == 0


@pytest.mark.parametrize("full", [False, pytest.param(True, marks=pytest.mark.skipif(not PROVE, reason="INV2_PROVE=1"))])
def test_crash_conformance(tmp_path, full):
    """SM2-001..006 + SM-001/008/013/021/023 under crashes: the real program equals the model
    after every crash point, every client step and every recovery (see the module doc)."""
    count, crash_points, trails = 0, set(), set()
    with _patches():
        for i, (spawn, attempt, k, post, sweep, rk) in enumerate(_scenarios(full)):
            d = tmp_path / f"s{i}"
            d.mkdir()
            trail = scenario(d, spawn, attempt, k, post, sweep, rk)
            trails.add(tuple(trail))
            if "Crash" in trail:
                j = trail.index("Crash")
                crash_points.add((spawn, attempt, trail[j - 1]))
            shutil.rmtree(d)
            count += 1
    _note(f"crash_conformance_{'full' if full else 'default'}", {
        "scenarios": count, "distinct_trails": len(trails),
        "crash_after": sorted({c[2] for c in crash_points}), "crash_points": len(crash_points),
    })  # fmt: skip
    assert count and len(crash_points) >= 10


@pytest.mark.skipif(not PROVE, reason="INV2_PROVE=1 (TLC, minutes)")
@pytest.mark.parametrize("name,states", [("Lifecycle", TLC_LIFECYCLE_STATES), ("Ledger", 59993)])
def test_tlc(name, states, tmp_path):
    jar = os.environ.get("INV2_TLA_JAR", str(Path.home() / "lab-cw/inv2/sm/tools/tla2tools-1.5.7.jar"))
    d = HERE / "models" / "inv2_sm"
    out = subprocess.run(
        ["java", "-cp", jar, "tlc2.TLC", "-workers", "2", "-deadlock", "-metadir", str(tmp_path),
         "-config", f"{name}.cfg", f"{name}.tla"],
        cwd=d, capture_output=True, text=True, timeout=1800,
    )  # fmt: skip
    _note(f"tlc_{name}", {"rc": out.returncode, "tail": out.stdout[-1500:]})
    assert "Model checking completed. No error has been found." in out.stdout, out.stdout[-3000:]
    assert f"{states} distinct states found, 0 states left on queue" in out.stdout

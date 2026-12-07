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

import hashlib
import itertools
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from _inv2_sm_common import (
    HERE,
    PROVE,
    TLC_LIFECYCLE_STATES,
    Counter,
    Model,
    _patches,
    _picker,
    scenario,
)
from inv2_sm_lifecycle import WRITES, bfs, successors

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


EDGES_N = 8269
EDGES_SHA256 = "c4c088ea024ea1601d16ac7d35afc6fb54ba547a5e614aa182b0b763976ed767"
CRASH_AFTER = frozenset({
    "IBind", "ISpawnErr", "ISpawnOk", "IStore", "RC", "RFin", "RJD", "RLD", "RN:nov:FAILED",
    "RN:ver:COMPLETED", "RN:ver:FAILED", "RNj", "RV", "RW", "RW:exc", "Submit",
})  # fmt: skip
SCENARIOS = {False: 59, True: 928}


def _edge_digest():
    from inv2_sm_lifecycle import INIT

    seen, todo, rows = {INIT}, [INIT], []
    while todo:
        s = todo.pop()
        for lab, t in successors(s, 3, 3):
            rows.append(f"{s!r}|{lab}|{t!r}")
            if t not in seen:
                seen.add(t)
                todo.append(t)
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def _note(name, data):
    out = os.environ.get("INV2_SM_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        (Path(out) / f"{name}.json").write_text(json.dumps(data, indent=1, sort_keys=True))


def test_model_bfs_matches_tlc_and_keeps_invariants():
    n, edges, bad = bfs(3, 3)
    assert bad == [], bad[:3]
    assert n == TLC_LIFECYCLE_STATES, n
    assert edges == EDGES_N, edges
    assert _edge_digest() == EDGES_SHA256  # pins every (state, label, state), not just the count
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


@pytest.mark.parametrize(
    "full", [False, pytest.param(True, marks=pytest.mark.skipif(not PROVE, reason="INV2_PROVE=1"))]
)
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
    assert count == SCENARIOS[full], count
    assert {c[2] for c in crash_points} == CRASH_AFTER, sorted({c[2] for c in crash_points})


@pytest.mark.skipif(not PROVE, reason="INV2_PROVE=1 (TLC, minutes)")
@pytest.mark.parametrize("name,states", [("Lifecycle", TLC_LIFECYCLE_STATES), ("Ledger", 59993)])
def test_tlc(name, states, tmp_path):
    jar = os.environ.get(
        "INV2_TLA_JAR", str(Path.home() / "lab-cw/inv2/sm/tools/tla2tools-1.5.7.jar")
    )
    d = HERE / "models" / "inv2_sm"
    out = subprocess.run(
        ["java", "-cp", jar, "tlc2.TLC", "-workers", "2", "-deadlock", "-metadir", str(tmp_path),
         "-config", f"{name}.cfg", f"{name}.tla"],
        cwd=d, capture_output=True, text=True, timeout=1800,
    )  # fmt: skip
    _note(f"tlc_{name}", {"rc": out.returncode, "tail": out.stdout[-1500:]})
    assert "Model checking completed. No error has been found." in out.stdout, out.stdout[-3000:]
    assert f"{states} distinct states found, 0 states left on queue" in out.stdout

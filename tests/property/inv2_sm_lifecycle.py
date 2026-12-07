# ruff: noqa: E501
"""inv2 sm: Python transcription of models/inv2_sm/Lifecycle.tla (no tests live here).

``successors(s)`` is the TLA+ Next relation action by action, with each nondeterministic choice
in the label (``RN:ver:COMPLETED``, ``VSettle:alive``...). ``bfs()`` enumerates the reachable
states; test_inv2_sm_crash.py asserts its count equals TLC's distinct-state count for the same
constants, which binds this file to the .tla, and then drives the REAL program along model paths
with a crash injected after every durable write, comparing the real state to this model.
"""

from __future__ import annotations

from collections import namedtuple

S = namedtuple("S", "st reqB orphan jr nv mark pc outc crashes subs recDone")

T = {
    "BOUND": {"DISPATCHED", "FAILED", "CANCELLED", "SUPERSEDED"},
    "DISPATCHED": {"COMPLETED", "FAILED"},
    "FAILED": {"SUPERSEDED"},
    "COMPLETED": set(),
    "CANCELLED": set(),
    "SUPERSEDED": set(),
}
IN_FLIGHT = {"BOUND", "DISPATCHED"}
# labels after which a durable write has happened (the TLA+ header lists file:line of each)
WRITES = {"IStore", "IBind", "IDrop", "ISpawnOk", "ISpawnErr", "IFail", "RJD", "RLD", "RW", "RC",
          "RV", "RNj", "RN", "RFin", "REnd", "VSettle", "VDone"}  # fmt: skip

INIT = S("NONE", "none", False, (), "none", False, "idle", "none", 0, 0, False)


def no_proc(s):
    return s.pc in ("idle", "dead")


def fin(o):
    return {"COMPLETED": "FC", "FAILED": "FF"}.get(o, "FX")


def verified(s):
    return "C" in s.jr and "FF" not in s.jr and s.nv == "ver"


def successors(s, max_crash=3, max_submit=3):
    out = []
    r = s._replace
    pc = s.pc
    if no_proc(s) and s.subs < max_submit:
        out.append(("Submit", r(subs=s.subs + 1, pc="IStore", recDone=False)))
    if pc == "IStore":
        out.append(("IStore", r(pc="IBind")))
    if pc == "IBind":
        if s.st == "NONE":
            out.append(("IBind", r(st="BOUND", reqB="whole", pc="ISpawn")))
        else:
            out.append(("IBind", r(pc="IDrop")))
    if pc == "IDrop":
        out.append(("IDrop", r(pc="idle")))
    if pc == "ISpawn":
        out.append(("ISpawnOk", r(pc="RRead")))
        out.append(("ISpawnErr", r(pc="IFail")))
    if pc == "IFail":
        out.append(("IFail", r(pc="idle", st="FAILED" if "FAILED" in T.get(s.st, set()) else s.st)))
    if pc == "RRead":
        out.append(("RRead", r(pc="RJD" if s.st == "BOUND" else "idle")))
    if pc == "RJD":
        out.append(("RJD", r(pc="idle") if "D" in s.jr else r(jr=(*s.jr, "D"), pc="RLD")))
    if pc == "RLD":
        if s.st == "BOUND":
            out.append(("RLD", r(st="DISPATCHED", pc="RW")))
        else:
            out.append(("RLD", r(jr=(*s.jr, "FX"), pc="idle")))
    if pc == "RW":
        out.append(("RW", r(jr=(*s.jr, "W"), pc="RC")))
        out.append(("RW:exc", r(jr=(*s.jr, "W"), pc="RFin", outc="FAILED")))
    if pc == "RC":
        out.append(("RC", r(jr=(*s.jr, "C"), pc="RV")))
    if pc == "RV":
        out.append(("RV", r(jr=(*s.jr, "V"), pc="RNj")))
    if pc == "RNj":
        out.append(("RNj", r(jr=(*s.jr, "N"), pc="RN")))
    if pc == "RN":
        out.append(("RN:ver:COMPLETED", r(nv="ver", outc="COMPLETED", pc="RFin")))
        out.append(("RN:ver:FAILED", r(nv="ver", outc="FAILED", pc="RFin")))
        out.append(("RN:nov:FAILED", r(nv="nov", outc="FAILED", pc="RFin")))
    if pc == "RFin":
        out.append(("RFin", r(jr=(*s.jr, fin(s.outc)), pc="REnd")))
    if pc == "REnd":
        out.append(("REnd", r(st=s.outc, pc="idle", outc="none")))
    if s.st == "BOUND":
        out.append(("Cancel", r(st="CANCELLED")))
    if s.st in ("BOUND", "FAILED"):
        for gone in (False, True):
            if not s.mark or gone:
                out.append(
                    (f"Supersede:{'gone' if gone else 'alive'}", r(st="SUPERSEDED", mark=False))
                )
    if not no_proc(s) and s.crashes < max_crash:
        out.append(("Crash", r(crashes=s.crashes + 1, pc="dead", outc="none",
                               orphan=s.orphan or pc in ("IStore", "IBind", "IDrop"))))  # fmt: skip
    if no_proc(s) and not s.recDone:
        out.append(("RecStart", r(pc="VSettle")))
    if pc == "VSettle":
        done = {"pc": "idle", "recDone": True}
        if s.st not in IN_FLIGHT:
            out.append(("VSettle", r(**done)))
        elif not s.jr:
            out.append(("VSettle", r(st="FAILED" if s.st == "BOUND" else s.st, **done)))
        elif verified(s):
            if s.st == "BOUND":
                out.append(("VSettle", r(st="DISPATCHED", pc="VDone")))
            else:
                out.append(("VSettle", r(st="COMPLETED", **done)))
        else:
            out.append(("VSettle:gone", r(st="FAILED", mark=False, **done)))
            out.append(("VSettle:alive", r(st="FAILED", mark=True, **done)))
    if pc == "VDone":
        out.append(("VDone", r(st="COMPLETED", pc="idle", recDone=True)))
    # TLA+ Supersede:alive and :gone without a mark are the same state; Next is a set
    return out


def invariants(s) -> list[str]:
    bad = []
    if s.st != "NONE" and s.reqB != "whole":
        bad.append("SM2-001 ReqWhole")
    if s.st in ("DISPATCHED", "COMPLETED") and "D" not in s.jr:
        bad.append("SM2-002 JournalFirst")
    if s.st == "COMPLETED" and not verified(s):
        bad.append("SM2-003 CompletedVerified")
    if s.jr.count("D") > 1 or s.jr.count("W") > 1:
        bad.append("SM2-004 OneDispatch")
    if s.mark and s.st != "FAILED":
        bad.append("SM2-005 MarkOnlyFailed")
    if s.recDone and s.pc == "idle" and s.st in IN_FLIGHT:
        bad.append("SM2-006 Settled")
    if s.st == "DISPATCHED" and not s.jr:
        bad.append("SM-023 NoDispatchedWithoutJournal")
    return bad


def trans_ok(a, b) -> bool:
    if a.st == "NONE":
        return b.st in ("NONE", "BOUND")
    return b.st == a.st or b.st in T[a.st]


def bfs(max_crash=3, max_submit=3, succ=successors):
    seen = {INIT}
    queue = [INIT]
    edges = 0
    bad = []
    while queue:
        s = queue.pop()
        for label, t in succ(s, max_crash, max_submit):
            edges += 1
            if not trans_ok(s, t):
                bad.append(("SM-001 Trans", s, label, t))
            if t not in seen:
                seen.add(t)
                queue.append(t)
                for b in invariants(t):
                    bad.append((b, s, label, t))
    return len(seen), edges, bad

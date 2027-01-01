# ruff: noqa: E501, BLE001
"""inv2 sm: the ownership ledger, round-1 bound doubled, plus a torn-write (crash) dimension.

- SM-001/007 + SM2-005/007 at 3 keys (round 1: 2 keys): the round-1 model of
  test_inv_sm_ledger.py, unchanged, explored with a third key and up to twice the states, every
  edge replayed on the real SQLite ledger (inv_sm_models.explore).
- SM2-008 (new) torn WAL tail: every ledger write is one SQLite transaction (ownership.py:204
  bind COMMIT, :311 set_status COMMIT). The WAL is cut at every frame boundary and every 512 bytes
  between the state before and after the write (a crash during the append); the reopened ledger
  must show exactly the before or the after state, never a mix and never an error.
TLC model of the same machine: models/inv2_sm/Ledger.tla (test_inv2_sm_crash.py::test_tlc).
"""

from __future__ import annotations

import os
import shutil
import sqlite3
from pathlib import Path

import pytest
import test_inv_sm_ledger as r1
from inv_sm_models import Spec, explore, note

from cairnwork.ownership import OwnershipLedger, OwnershipUnknown

PROVE = os.environ.get("INV2_PROVE") == "1"
KEYS3 = ("k0", "k1", "k2")
ACTIONS3 = [
    *r1.ACTIONS,
    ("bind", "k2", "r0", "c0"),
    ("bind", "k2", "r1", "c1"),
    ("set", "k2", "DISPATCHED"),
    ("set", "k2", "SUPERSEDED"),
    ("set", "k1", "FAILED"),
]


def _obs_real3(ledger):
    rows = []
    for k in KEYS3:
        try:
            r = ledger.get(idempotency_key=k)
        except OwnershipUnknown:
            continue
        rows.append((k, r.owner, r.card_hash, r.request_digest, r.status))
    flight = sorted(r.idempotency_key for r in ledger.in_flight())
    return tuple(sorted(rows)), tuple(flight)


SPEC3 = Spec(
    "ledger3", r1._init, r1._open, ACTIONS3, r1._enabled, r1._step_model, r1._step_real,
    r1._obs_model, _obs_real3, r1._key,
)  # fmt: skip


def _active_per_card_ok(obs):
    rows = obs[0]
    act = [r[2] for r in rows if r[4] not in r1.INACTIVE]
    return len(act) == len(set(act))


@pytest.mark.skipif(not PROVE, reason="INV2_PROVE=1 (~45s on M1)")
def test_ledger_3keys_matches_model_and_keeps_invariants(tmp_path):
    cap = 6000  # round 1: cap 800 at 2 keys
    out = explore(SPEC3, tmp_path, max_states=cap)
    assert 400 <= out.states < cap, out.states  # below the cap: the space was exhausted
    for e in out.edges:
        b, a = r1._st(e), e.obs_after
        after = {row[0]: row[4] for row in a[0]}
        for k, s in b.items():  # SM-001: only TRANSITIONS moves, keys never vanish
            assert after[k] == s or after[k] in r1.TABLE[s], e
        assert _active_per_card_ok(a), e  # SM-007
    note("SM2-ledger3", f"{out.states} states, {len(out.edges)} edges", f"3 keys, cap {cap}")


def _snap(src: Path, dst: Path):
    dst.mkdir()
    for f in src.iterdir():
        if f.name.startswith("o.sqlite"):
            shutil.copy2(f, dst / f.name)


def _obs_dir(d: Path):
    if (d / "o.sqlite-shm").exists():
        (d / "o.sqlite-shm").unlink()  # a crash loses the shared-memory index
    led = OwnershipLedger(d / "o.sqlite")
    return _obs_real3(led)


OPS = [
    ("bind", "k0", "r0", "c0"),
    ("set", "k0", "DISPATCHED"),
    ("set", "k0", "FAILED"),
    ("bind", "k1", "r1", "c1"),
    ("set", "k1", "CANCELLED"),
    ("set", "k0", "SUPERSEDED"),
    ("bind", "k2", "r0", "c0"),
]


def test_sm2_008_torn_wal_tail_is_before_or_after(tmp_path):
    live = tmp_path / "live"
    live.mkdir()
    led = OwnershipLedger(live / "o.sqlite")
    pin = sqlite3.connect(live / "o.sqlite")  # keeps the WAL from being checkpointed away
    pin.execute("PRAGMA wal_autocheckpoint=0")
    pin.execute("SELECT count(*) FROM sqlite_master").fetchall()
    cuts = 0
    for i, op in enumerate(OPS):
        before = tmp_path / f"b{i}"
        _snap(live, before)
        ob = _obs_real3(led)
        assert r1._step_real(led, op) not in ("OperationalError", "DatabaseError"), op
        oa = _obs_real3(led)
        assert oa != ob, op
        wal = live / "o.sqlite-wal"
        if not wal.exists():
            pytest.fail("ledger checkpointed the WAL; the torn-tail test cannot cut it")
        data = wal.read_bytes()
        lo = (before / "o.sqlite-wal").stat().st_size if (before / "o.sqlite-wal").exists() else 0
        offs = sorted(
            {
                *range(lo, len(data) + 1, 512),
                *range(lo, len(data) + 1, 4096 + 24),
                len(data),
                len(data) - 1,
            }
        )
        for off in offs:
            d = tmp_path / f"c{i}_{off}"
            _snap(live, d)
            (d / "o.sqlite-wal").write_bytes(data[:off])
            got = _obs_dir(d)
            assert got in (ob, oa), (op, off, got)
            if off == len(data):
                assert got == oa
            cuts += 1
            shutil.rmtree(d)
    pin.close()
    assert cuts >= 50
    note(
        "SM2-008",
        f"{len(OPS)} writes, {cuts} cut points, each = before or after (no counterexample found; "
        "ops have no fence= and no SUPERSEDED-while-marked, cuts are sampled)",
        "7 hand-picked ops, sampled cuts",
        label="NO_CEX_FOUND",
    )

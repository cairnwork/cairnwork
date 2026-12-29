"""#2239 as a property: what reap() takes off its count is only a collector it lists, and a
process that left the collector's group is still a process. Over generated runs, each the states
of the collector and of a few other processes at successive looks: the answer is never less than
what the count's own look shows besides the collector, nor less than what the first look showed
and the end of the wait still lists; and never more than the processes ever listed. A live
collector's group stays left out. Fake process table and clock: no real process is listed or
signalled."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import proc_ns, verifier_account, verifier_group, verifier_seen
from cairnwork.verifier_account import VerifierAccount

# MAIN: the collector's group id (the unlisted sudo); COLL: the collector, sudo's child
MAIN, COLL = 100, 1000
# one letter per look, the last one repeats. R running, Z zombie, - not listed
COLLECTOR = st.sampled_from(["RRR", "R--", "RR-", "---", "RZ-", "RZZ", "ZZZ"])
# G in the collector's group, O outside it (never back in), - not listed (ended, or not yet born)
OTHER = st.sampled_from(["GGG", "GG-", "G--", "GOO", "GO-", "GGO", "OOO", "OO-", "O--", "-OO"])


@given(COLLECTOR, st.lists(OTHER, max_size=4))
@example("R--", ["-OO"])  # the collector ended; a process seen only after it
@example("RZ-", ["GO-"])  # a child left the group during the wait, then ended
def test_reap_never_counts_less_than_its_looks_show(collector, others):
    looks: list[dict[int, tuple[int, int, int, str]]] = []
    now = 0.0

    def rows(user, timeout):
        at = min(len(looks), 2)
        table = {}
        if collector[at] != "-":
            table[COLL] = (COLL, MAIN, MAIN, collector[at])
        for pid, life in enumerate(others, 2000):
            if life[at] != "-":
                inside = life[at] == "G"
                table[pid] = (pid, COLL if inside else 1, MAIN if inside else pid, "R")
        looks.append(table)
        return list(table.values())

    def sleep(seconds):
        nonlocal now
        now += seconds

    with pytest.MonkeyPatch.context() as patch:
        linux = SimpleNamespace(platform="linux")  # no exempt daemons: every pid counts
        for module in (verifier_account, verifier_group, verifier_seen):
            patch.setattr(module, "sys", linux)
        patch.setattr(proc_ns, "sandbox_members", lambda group: set())
        patch.setattr(verifier_group, "_rows", rows)
        patch.setattr(verifier_group, "_now", lambda: now)
        patch.setattr(verifier_group, "_sleep", sleep)
        patch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})
        patch.setattr(VerifierAccount, "_kill_until_clean", lambda self, attempts, deadline: 0)
        got = VerifierAccount(user="x", root=Path("/nonexistent")).reap(1, group=MAIN)

    def live(look):
        return COLL in look and look[COLL][3] != "Z"

    def grouped(look):
        return {pid for pid, row in look.items() if pid != COLL and row[2] == MAIN}

    first, waited, counted = looks[0], looks[-2], looks[-1]
    at_count = set(counted) - {COLL} - (grouped(counted) if live(counted) else set())
    kept = set(first) - {COLL} - grouped(first)
    if not live(waited):  # by pid alone, in the group or out of it
        kept |= grouped(first) & set(waited)
    ever = set().union(*looks) - {COLL}

    drawn = f"collector={collector} others={others} looks={len(looks)}"
    assert got >= len(at_count), f"{drawn}: {got} counted, the count's look shows {at_count}"
    assert got >= len(kept), f"{drawn}: {got} counted, listed until the wait ended {kept}"
    assert got <= len(ever), f"{drawn}: {got} counted, only {ever} ever listed"

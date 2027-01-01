"""#2238 as a property: only what is positively the run's own comes off the account's count.
``main`` stands for the collector, so it comes off only when the collector is listed; and the
processes of a sandbox are left out only when there is one sandbox to call the run's. Fake process
table, clock and /proc: no real process is listed or signalled."""

from __future__ import annotations

import tempfile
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


@given(st.booleans(), st.integers(0, 4), st.integers(0, 3), st.sampled_from([0, 1]))
@example(False, 2, 0, 1)  # the collector ended just before the look
@example(True, 2, 0, 1)  # the collector is listed: it, and only it, comes off
def test_main_comes_off_the_collector_only(listed, outside, inside, main):
    rows = [(COLL, MAIN, MAIN, "R")] if listed else []
    rows += [(2000 + n, 1, 2000 + n, "R") for n in range(outside)]
    rows += [(3000 + n, 1, MAIN, "R") for n in range(inside)]
    now = 0.0

    def sleep(seconds):
        nonlocal now
        now += seconds

    with pytest.MonkeyPatch.context() as patch:
        linux = SimpleNamespace(platform="linux")  # no exempt daemons: every pid counts
        for module in (verifier_account, verifier_group, verifier_seen):
            patch.setattr(module, "sys", linux)
        patch.setattr(proc_ns, "sandbox_members", lambda group: set())
        patch.setattr(verifier_group, "_rows", lambda user, timeout: list(rows))
        patch.setattr(verifier_group, "_now", lambda: now)
        patch.setattr(verifier_group, "_sleep", sleep)
        patch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})
        account = VerifierAccount(user="x", root=Path("/nonexistent"))
        deadline = verifier_group.time.monotonic() + 30
        kept = verifier_group.settle(account, MAIN, main, deadline)

    # a listed, live collector's group is its own; with no collector listed it is left over
    others = outside + (0 if listed else inside)
    drawn = f"listed={listed} outside={outside} inside={inside} main={main}"
    want = others + max(listed - main, 0)
    assert kept == want, f"{drawn}: {kept} kept, {want} listed besides what main stands for"


# process n is pid 101+n; its parent is an earlier pid, the run's leader, or (last) outside it
TREE = st.lists(st.tuples(st.integers(0, 20), st.booleans()), min_size=1, max_size=8)


@given(TREE)
@example([(0, True), (1, False)])  # one sandbox
@example([(0, True), (0, True)])  # a second init beside it
@example([(0, True), (1, True)])  # a namespace inside the sandbox
def test_only_a_single_sandbox_is_left_out_of_the_count(tree):
    parents, inits = {}, set()
    for n, (choice, init) in enumerate(tree):
        pick = choice % (n + 2)
        parents[101 + n] = 1 if pick == n + 1 else MAIN + pick
        if init:
            inits.add(101 + n)

    with tempfile.TemporaryDirectory() as proc:
        for pid, parent in {MAIN: 1, **parents}.items():
            (Path(proc) / str(pid)).mkdir()
            nspid = f"{pid}\t1" if pid in inits else str(pid)
            (Path(proc) / str(pid) / "status").write_text(f"PPid:\t{parent}\nNSpid:\t{nspid}\n")
        got = proc_ns.sandbox_members(MAIN, proc)

    def line(pid):  # the process and its ancestors
        chain = [pid]
        while chain[-1] in parents:
            chain.append(parents[chain[-1]])
        return chain

    under = [pid for pid in parents if line(pid)[-1] == MAIN]
    tops = [p for p in under if p in inits and not inits.intersection(line(p)[1:])]
    want = {pid for pid in under if tops[0] in line(pid)} if len(tops) == 1 else set()
    assert got == want, f"parents={parents} inits={inits}: {got} left out, the run's is {want}"

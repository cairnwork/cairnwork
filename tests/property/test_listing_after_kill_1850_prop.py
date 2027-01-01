"""#1850 (#1819): the listing of what reap() counted never costs the kill anything. Before the
kill there is one raw ps read, and the kill's deadline moves by that read's time alone: nothing is
filtered or shown until the kill is over, however slow that is. Past its own BUDGET the listing
says ``listing=incomplete`` and the count stands. Each entry names its parent, the reasons carry
``main=<n>``, the caller's main run is not listed, the listing is never longer than the count, and
``listing=incomplete`` is said exactly when what is listed disagrees with the count. Fake ps and
clock: no real process is listed or signalled."""

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import survivor_argv, verifier_account, verifier_seen
from cairnwork.verifier_account import VerifierAccount

COLLECTOR, SUDO_PID, START = 500, 999, 1000.0  # SUDO_PID: the collector's parent, never listed
NAMES = st.sampled_from(["python", "sleep", "git", "node", "x[y]:z"])

Row = tuple[int, int, str]  # (pid, ppid, comm)


def _shown(comm: str) -> str:
    return comm if comm in survivor_argv.PROGRAMS else survivor_argv.HIDDEN


def _reap(counted: list[Row], listed: list[Row], main: int, read_s=0.0, show_s=0.0, junk=False):
    """reap(main) where the count's ps shows ``counted``, the listing's ps ``listed`` after
    ``read_s`` seconds, and filtering each name takes ``show_s``. Returns (answer, events, the
    deadline the kill got, the listing read's timeout)."""
    now = START
    events: list[str] = []
    seen: dict[str, float] = {}

    def run(argv, **kwargs):
        nonlocal now
        assert argv[0] == "/bin/ps", argv
        if argv[-1] == "pid=,ppid=":
            events.append("count")
            out = "".join(f"{pid} {ppid}\n" for pid, ppid, _ in counted)
        else:
            events.append("read")
            seen["timeout"] = kwargs["timeout"]
            now += read_s
            out = "".join(f"{pid} {ppid} S 00:01 {comm}\n" for pid, ppid, comm in listed)
            out += "garbled\n" if junk else ""
        return subprocess.CompletedProcess(argv, 0, out, "")

    def kill(self, attempts, deadline):
        events.append("kill")
        seen["deadline"] = deadline
        return 0

    real_prefix = survivor_argv.prefix

    def prefix(text):
        nonlocal now
        events.append("shown")
        now += show_s
        return real_prefix(text)

    with pytest.MonkeyPatch.context() as patch:
        clock = SimpleNamespace(monotonic=lambda: now)
        for module in (verifier_account, verifier_seen):
            patch.setattr(module, "sys", SimpleNamespace(platform="linux"))  # no exempt daemons
            patch.setattr(module, "time", clock)
        patch.setattr(subprocess, "run", run)
        patch.setattr(survivor_argv, "prefix", prefix)
        patch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})
        patch.setattr(VerifierAccount, "_kill_until_clean", kill)
        got = VerifierAccount(user="x", root=Path("/nonexistent")).reap(main)
    return got, events, seen["deadline"], seen.get("timeout")


@given(st.integers(1, 8), st.sampled_from([0, 1, 4, 20]), st.integers(0, 5))
@example(2, 4, 3)  # filtering before the kill would move the kill's deadline
@example(8, 20, 0)  # the listing runs out of its own budget
def test_only_the_one_read_happens_before_the_kill(escaped, show_s, read_s):
    rows = [(2000 + i, 1, "sleep") for i in range(escaped)]
    got, events, deadline, timeout = _reap(rows, rows, 0, read_s, show_s)
    assert events[:3] == ["count", "read", "kill"], f"work before the kill: {events}"
    assert events.count("read") == 1
    assert deadline == START + verifier_account.PROBE_DEADLINE_SECONDS + read_s
    assert timeout is not None and timeout <= 5.0  # half of the 10 s BUDGET
    fit = 5  # MAX_LISTED; and only the entries started before BUDGET ran out, one name each
    if show_s:
        fit = min(fit, -(-10 // show_s))
    assert int(got) == escaped, "the listing never changes the count"
    assert got.argv == ("sleep S 00.01 ppid=1/-",) * min(escaped, fit)
    assert ("listing=incomplete" in got.reasons) == (escaped > min(escaped, fit))
    assert (verifier_seen.BUDGET, survivor_argv.MAX_LISTED) == (10.0, 5)


@st.composite
def _tables(draw):
    """(the escaped processes, each a child of launchd or of an earlier one; those the listing's
    read shows: some may have ended since the count, or new ones appeared)."""
    escaped: list[Row] = []
    for i in range(draw(st.integers(0, 7))):
        parent = draw(st.sampled_from([1, *(pid for pid, _, _ in escaped)]))
        escaped.append((2000 + i, parent, draw(NAMES)))
    size = draw(st.integers(0, len(escaped) + 2))
    late = [(3000 + i, 1, "git") for i in range(size - len(escaped))]
    return escaped, escaped[:size] + late


@given(_tables(), st.sampled_from([0, 1]), st.booleans())
@example(([(2000, 1, "x[y]:z"), (2001, 2000, "sleep")],) * 2, 1, False)  # parents, main dropped
@example(([(2000, 1, "git")], [(2000, 1, "git"), (3000, 1, "git")]), 1, False)  # cut to the count
@example(([(2000, 1, "git"), (2001, 1, "git")], [(2000, 1, "git")]), 0, False)  # one ended
@example(([(2000, 1, "git")],) * 2, 0, True)  # a row ps garbled
def test_the_listing_says_where_it_disagrees_with_the_count(tables, main, junk):
    escaped, listed = tables
    own = [(COLLECTOR, SUDO_PID, "pytest")] * main
    got, _, _, _ = _reap(own + escaped, own + listed, main, junk=junk)
    assert int(got) == len(escaped), "the listing never changes the count"
    if not escaped:
        assert (got.argv, got.reasons) == ((), ())
        return
    names = {pid: comm for pid, _, comm in own + listed}

    def entry(pid: int, ppid: int, comm: str) -> str:
        parent = _shown(names[ppid]) if ppid in names else "-"
        return f"{_shown(comm)} S 00.01 ppid={ppid}/{parent}"

    ordered = sorted(listed, key=lambda row: row[1] == 1)  # launchd children last
    most = min(len(escaped), survivor_argv.MAX_LISTED)
    assert got.argv == tuple(entry(*row) for row in ordered[:most])
    differs = junk or len(listed) != len(escaped) or len(listed) > survivor_argv.MAX_LISTED
    partial = ("listing=incomplete",) if differs else ()
    assert got.reasons == ("account-escaped", *partial, f"main={main}")

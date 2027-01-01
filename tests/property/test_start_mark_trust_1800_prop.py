"""#1800 (Closes #1796) as a property. A dead run's cleanup lets its sweep discount older
processes only by a start mark it can trust: the one form ``boot_mark()`` writes, from this boot,
not later than now. Any other marker content gives the sweep "" (every process counts). And a
process leaves the Linux table only when all of it is a zombie: one live or unseen thread keeps it.
Fake boot id, clock, sweep and /proc: nothing is read from the host or signalled."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import confined, proc_linux, proc_start
from cairnwork import verify_candidate as module
from cairnwork.intake import Intake

BOOT = "11111111-2222-3333-4444-555555555555"
ATTEMPT = "a0123456789abcdef"
NOW = 5000.5
SECONDS = st.floats(0, 1e7, allow_nan=False).filter(lambda s: "e" not in repr(s))
# (marker content, whether it may be trusted)
MARKS = st.one_of(
    SECONDS.map(lambda s: (f"{BOOT} {s!r}", s <= NOW)),
    SECONDS.map(lambda s: (f"another-boot {s!r}", False)),
    st.sampled_from(["", BOOT, f"{BOOT} -1.0", f"{BOOT} nan", f"{BOOT} 1e3", f"{BOOT} 10.0 x"]).map(
        lambda text: (text, False)
    ),
    st.text(max_size=20).map(lambda text: (text, False)),
)


@given(MARKS)
@example((f"{BOOT} 1000.5", True))  # the bug: cleanup swept without the run's own mark
@example((f"{BOOT} 5000.5", True))  # exactly now
@example((f"{BOOT} 9000.5", False))  # from the future: it would hide survivors
@example(("another-boot 10.0", False))
def test_the_sweep_gets_the_markers_start_mark_only_when_it_can_be_trusted(drawn):
    mark, trusted = drawn
    seen: list[str] = []

    def sweep(*_args, **kwargs):
        seen.append(kwargs.get("dispatched", ""))
        return confined.Sweep(listed=True)

    with (
        tempfile.TemporaryDirectory() as tmp,
        mock.patch.object(proc_start, "LINUX", True),
        mock.patch.object(proc_start, "_boot_id", lambda _proc: BOOT),
        mock.patch.object(proc_start, "boot_mark", lambda proc="/proc": f"{BOOT} {NOW!r}"),
        mock.patch.object(module, "sweep_marked", sweep),
    ):
        state = Path(tmp).resolve()
        (state / "verify-runs").mkdir()
        (state / "config.json").write_text('{"verifier_account": false}')
        (state / "verify-runs" / ATTEMPT).write_bytes(mark.encode())
        out = module.cleanup(Intake(state))

    assert out["cleaned"] == [ATTEMPT], f"{mark!r}: {out}"
    assert seen, "the attempt was called clean without a look at its processes"
    assert set(seen) == {mark if trusted else ""}, f"marker {mark!r}: the sweep got {seen}"


STATES = st.sampled_from(["Z", "S", "R", "D"])
# the threads' states; "no-task": there is no task directory; "unlisted": it cannot be listed
THREADS = st.one_of(
    st.lists(STATES, min_size=1, max_size=4), st.sampled_from(["no-task", "unlisted"])
)


@given(STATES, THREADS)
@example("Z", ["Z", "S"])  # the main thread has exited, another one still runs
@example("Z", "unlisted")
@example("Z", ["Z"])
@example("Z", "no-task")
def test_a_process_is_left_out_only_when_all_of_it_is_a_zombie(main, threads):
    real_listdir = os.listdir
    with tempfile.TemporaryDirectory() as proc:
        base = Path(proc, "900")
        base.mkdir()
        (base / "status").write_text("Uid:\t7\t7\t7\t7\n")
        (base / "stat").write_text(f"900 (x) {main} 1 900 900\n")
        (base / "environ").write_bytes(b"A=1\0")
        if threads != "no-task":
            (base / "task").mkdir()
            for tid, state in enumerate(threads if isinstance(threads, list) else ["Z"], 900):
                (base / "task" / str(tid)).mkdir()
                (base / "task" / str(tid) / "stat").write_text(f"{tid} (x) {state} 1 900 900\n")

        def listdir(path="."):
            if threads == "unlisted" and str(path) == f"{base}/task":
                raise PermissionError(13, "Permission denied", str(path))
            return real_listdir(path)

        with mock.patch.object(os, "listdir", listdir):
            rows = proc_linux._linux_processes(proc)

    dead = main == "Z" and (
        threads == "no-task" or (threads != "unlisted" and set(threads) == {"Z"})
    )
    assert rows is not None
    assert [row[0] for row in rows] == ([] if dead else [900]), f"{main} {threads}: {rows}"

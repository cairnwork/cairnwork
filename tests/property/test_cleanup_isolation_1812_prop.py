"""#1812 (Refs #1802) as a property. A step of the verify cleanup that cannot be done costs only
its own attempt: cleanup returns, keeps and names that attempt, and finishes every other one.
And the bytes of a process name never change who owns the process or when it started. Errors are
injected, the process table is a directory of files: nothing is signalled."""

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

# what stands in the way of one attempt; only the first two let it be cleaned
CLEANABLE = ("none", "index-file")
FAULTS = st.sampled_from([*CLEANABLE, "index-dir", "marker-unopenable", "marker-stays"])


def _orphan(state: Path, attempt: str, fault: str) -> None:
    (state / "verify-runs" / attempt).write_text("")
    index = state / "runs" / f"{attempt}.index"
    if fault == "index-file":
        index.write_text("x")
    if fault == "index-dir":  # unlink() cannot remove it
        index.mkdir()
        (index / "inner").write_text("x")


def _cleanup(state: Path, faults: dict[str, str], unlisted: bool) -> dict:
    """``cleanup`` with the faults that need injecting; its processes are all shown gone."""
    markers = state / "verify-runs"
    real_open, real_unlink, real_iterdir = os.open, Path.unlink, Path.iterdir

    def fault_of(path) -> str:
        path = Path(path)
        return faults.get(path.name, "") if path.parent == markers else ""

    def denied(path):
        raise PermissionError(13, "Permission denied", str(path))

    def open_(path, *args, **kwargs):
        if fault_of(path) == "marker-unopenable":
            denied(path)
        return real_open(path, *args, **kwargs)

    def unlink(self, *args, **kwargs):
        if fault_of(self) == "marker-stays":
            denied(self)
        return real_unlink(self, *args, **kwargs)

    def iterdir(self):
        if unlisted and self == markers:
            denied(self)
        return real_iterdir(self)

    with (
        mock.patch.object(module, "sweep_marked", lambda *_a, **_k: confined.Sweep(listed=True)),
        mock.patch.object(os, "open", open_),
        mock.patch.object(Path, "unlink", unlink),
        mock.patch.object(Path, "iterdir", iterdir),
    ):
        return module.cleanup(Intake(state))


@given(st.lists(FAULTS, min_size=1, max_size=4), st.booleans())
@example(["index-dir", "none"], False)  # the bug: the OSError left the later attempt uncleaned
@example(["marker-unopenable", "none"], False)
@example(["marker-stays", "index-file"], False)
@example(["none"], True)  # markers that cannot be listed are not "no markers"
def test_a_blocked_attempt_is_kept_and_every_other_one_is_cleaned(drawn, unlisted):
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp).resolve()
        (state / "verify-runs").mkdir()
        (state / "runs").mkdir()
        (state / "config.json").write_text('{"verifier_account": false}')
        faults = {f"a{n:016x}": fault for n, fault in enumerate(drawn)}
        for attempt, fault in faults.items():
            _orphan(state, attempt, fault)

        out = _cleanup(state, faults, unlisted)

        cleaned = [a for a, fault in faults.items() if fault in CLEANABLE and not unlisted]
        kept = ["verify-runs"] if unlisted else [a for a in faults if a not in cleaned]
        assert out["cleaned"] == cleaned, f"{faults}: {out}"
        assert out.get("kept", []) == kept, f"{faults}: {out}"
        left = sorted(p.name for p in (state / "verify-runs").iterdir())
        assert left == [a for a in faults if a not in cleaned], f"{faults}: markers {left}"


NAMES = st.binary(min_size=1, max_size=15).filter(lambda raw: b"\n" not in raw and b"\0" not in raw)


@given(NAMES, st.integers(1, 60_000), st.integers(2, 2**22), st.integers(0, 2**40))
@example(b"\xff\xfe", 1, 4242, 100)  # the bug: another user's process was counted as ours
@example(b"a) Z (\x80", 7, 77, 0)
@example(b"sleep", 1, 4242, 100)
def test_the_bytes_of_a_process_name_change_neither_owner_nor_start(name, other, pgid, ticks):
    uid = os.getuid() + other
    with tempfile.TemporaryDirectory() as proc:
        base = Path(proc, "900")
        base.mkdir()
        ids = f"{uid}\t{uid}\t{uid}\t{uid}".encode()
        (base / "status").write_bytes(b"Name:\t" + name + b"\nUid:\t" + ids + b"\n")
        fields = f") S 1 {pgid} {'0 ' * 16}{ticks} 0\n".encode()
        (base / "stat").write_bytes(b"900 (" + name + fields)
        (base / "environ").write_bytes(b"A=1\0")

        rows = proc_linux._linux_processes(proc)
        started = proc_start.boot_start(900, proc)

    assert rows is not None
    assert [row[:3] for row in rows] == [(900, pgid, uid)], f"name={name!r}: {rows}"
    assert started == ticks / os.sysconf("SC_CLK_TCK"), f"name={name!r}: {started}"

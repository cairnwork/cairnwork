"""F04 (sweep and takeover edges): crash-recovery helpers stay total and refuse early.

* 619a34f2a7: the /proc restriction probe survives mountinfo bytes that are not UTF-8, and the
  boot-relative dispatch mark is trusted only in the exact spelling ``boot_mark()`` writes.
* d342e63c2d: ``status`` reports a held (unswept) attempt only for BOUND and FAILED tasks, and a
  ``supersede`` the status machine forbids refuses before the worker is swept.

Targets are reached through public module functions that exist in the parent commits; a missing
module is skipped only under PROP_PARENT_MODE=1.
"""

from __future__ import annotations

import importlib
import os
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _need(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"parent commit does not contain {name}")
        raise


@settings(max_examples=25, deadline=None)
@given(
    st.binary(max_size=200),
    st.sampled_from([b"", b"\xff\xfe", b"\xc3\x28", b"\x80", b"\xed\xa0\x80"]),
    st.booleans(),
)
def test_proc_restriction_probe_is_total_over_any_mountinfo_bytes(
    noise: bytes, bad: bytes, with_proc: bool
) -> None:
    restriction = _need("cairnwork.proc_restrict").restriction
    proc_line = b"25 20 0:23 / /proc rw,nosuid - proc proc rw,hidepid=2\n"
    data = noise + bad + b"\n" + (proc_line if with_proc else b"")
    with tempfile.TemporaryDirectory(prefix="f04-mountinfo-") as tmp:
        path = Path(tmp) / "mountinfo"
        path.write_bytes(data)
        try:
            reason = restriction(str(path))
        except Exception as exc:  # noqa: BLE001 - the property is that nothing escapes
            raise AssertionError(f"restriction() raised {type(exc).__name__}: {exc}") from exc
    assert isinstance(reason, str)
    if with_proc and b"\n25 20 0:23 / /proc" not in noise and b"/proc" not in noise + bad:
        assert reason == "hidepid=2 on /proc"


_BOOT_ID = "0123abcd-0000-4000-8000-00000000beef"


@settings(max_examples=25, deadline=None)
@given(
    st.sampled_from(
        [
            "1e3",
            "1_0.5",
            "+1000.5",
            "1000.5e0",
            " 1000.5",
            "1000.5 ",
            "1000",
            "inf",
            "nan",
            "１０００.５",
            "01000.5",
            "1000.50",
            "0x10.8",
            ".5",
            "1000.",
        ]
    ),
    st.integers(min_value=1, max_value=3),
)
def test_only_the_exact_boot_mark_spelling_filters_old_processes(spelling: str, count: int) -> None:
    proc_start = _need("cairnwork.proc_start")
    with tempfile.TemporaryDirectory(prefix="f04-proc-") as tmp:
        proc = Path(tmp)
        (proc / "sys/kernel/random").mkdir(parents=True)
        (proc / "sys/kernel/random/boot_id").write_text(_BOOT_ID + "\n")
        pids = list(range(900, 900 + count))
        for pid in pids:  # every process "started" at boot: older than any positive mark
            (proc / str(pid)).mkdir()
            (proc / str(pid) / "stat").write_text(f"{pid} (x) S " + "0 " * 18 + "0 0\n")
        previous = proc_start.LINUX
        proc_start.LINUX = True
        try:
            kept = proc_start.not_older(pids, f"{_BOOT_ID} {spelling}", 1.0, str(proc))
            exact = proc_start.not_older(pids, f"{_BOOT_ID} 1000.5", 1.0, str(proc))
        finally:
            proc_start.LINUX = previous
        assert kept == pids, (spelling, kept)  # not the canonical spelling: strict, keep all
        assert exact == [], exact  # the control: the exact spelling still filters them


def _held_ledger(state_root: Path, status: str):
    intake_module = _need("cairnwork.intake")
    ownership = _need("cairnwork.ownership")
    unswept = _need("cairnwork.unswept")
    state = state_root / "state"
    state.mkdir()
    intake = intake_module.Intake(state)
    task_id = intake.ledger.bind("key", {"task": 1}, ownership.OWNER, "card").record.task_id
    path = {
        "BOUND": [],
        "DISPATCHED": ["DISPATCHED"],
        "FAILED": ["DISPATCHED", "FAILED"],
        "COMPLETED": ["DISPATCHED", "COMPLETED"],
        "CANCELLED": ["CANCELLED"],
    }[status]
    for step in path:
        intake.ledger.set_status(task_id, step)
    intake.ledger._on_conn(unswept.mark, task_id, "attempt-a1", "")
    return intake, task_id


@settings(max_examples=25, deadline=None)
@given(st.sampled_from(["BOUND", "DISPATCHED", "FAILED", "COMPLETED", "CANCELLED"]))
def test_status_shows_a_held_attempt_only_for_bound_and_failed_tasks(status: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f04-unswept-") as tmp:
        intake, task_id = _held_ledger(Path(tmp), status)
        shown = intake.status(task_id=task_id)["unswept"]
        if status in ("BOUND", "FAILED"):
            assert shown is not None and shown["attempt_id"] == "attempt-a1"
        else:
            assert shown is None


@settings(max_examples=25, deadline=None)
@given(st.sampled_from(["DISPATCHED", "COMPLETED", "CANCELLED"]))
def test_a_forbidden_supersede_refuses_before_the_worker_is_swept(status: str) -> None:
    takeover = _need("cairnwork.takeover")
    ownership = _need("cairnwork.ownership")
    if "SUPERSEDED" in ownership.TRANSITIONS.get(status, frozenset()):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("status can be superseded in this revision")
        pytest.fail("a forbidden supersede transition is allowed on main")
    swept: list[bool] = []
    original = takeover.sweep_marked
    takeover.sweep_marked = lambda *a, **k: swept.append(True) or original(*a, **k)
    try:
        with tempfile.TemporaryDirectory(prefix="f04-supersede-") as tmp:
            intake, task_id = _held_ledger(Path(tmp), status)
            with pytest.raises(ownership.InvalidStatusTransition):
                takeover.supersede(intake.ledger, task_id)
            assert not swept, "the worker was swept before the transition was refused"
            assert intake.ledger.get(task_id=task_id).status == status
    finally:
        takeover.sweep_marked = original

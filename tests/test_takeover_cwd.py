"""The takeover sweep also ties a process whose environment macOS withholds to the attempt by a
working directory inside its clone, which the finished run has already removed. Real
``sweep_marked`` and ``kill_withheld_in`` over a fake process table and fake readers: no real
process is read or signalled (docs/SECURITY.md: no live probe of proc_cwd)."""

import os
import signal
import struct
import time

import pytest
from test_proc_cwd import _procargs
from test_takeover import _failed_task

import cairnwork.confined as confined
from cairnwork import proc_cwd, takeover
from cairnwork.intake import Intake
from cairnwork.journal import Journal
from cairnwork.ownership import TakeoverRefused

ATTEMPT = "a0123456789abcdef"
FAKE = 5_000_001  # above any real pid


class World:
    """One fake owner process, alive until a kill reaches it."""

    def __init__(self):
        self.cwd, self.alive, self.refuses, self.signals = "", True, False, []
        self.began = time.time() + 5  # after the attempt was journaled

    def rows(self):
        return [(FAKE, FAKE, os.getuid(), ["/bin/sleep", "60"])] if self.alive else []

    def kill(self, pid, sig):
        if pid != FAKE:
            raise AssertionError(f"a real pid reached os.kill: {pid}")
        self.signals.append(sig)
        if self.refuses:
            raise PermissionError(1, "Operation not permitted")
        self.alive = False


@pytest.fixture
def world(monkeypatch):
    found = World()

    def no_system():
        raise AssertionError("a real process reader was called")

    monkeypatch.setattr(proc_cwd.os, "kill", found.kill)  # first: before any reader is faked
    monkeypatch.setattr(proc_cwd, "_system", no_system)
    monkeypatch.setattr(proc_cwd, "_MACOS", True)
    monkeypatch.setattr(proc_cwd, "_argmax", lambda: 4096)
    monkeypatch.setattr(proc_cwd, "_sysctl", lambda names, size: _procargs([b"x"], []))
    monkeypatch.setattr(proc_cwd, "_platform_binary", lambda pid: True)
    monkeypatch.setattr(proc_cwd, "_started", lambda pid: struct.pack("<QQ", int(found.began), 0))
    monkeypatch.setattr(proc_cwd, "cwd_of", lambda pid: found.cwd)
    monkeypatch.setattr(confined, "_processes_with_environment", found.rows)
    monkeypatch.setattr(confined, "_restricted", lambda: "")
    monkeypatch.setattr(confined, "CONFIRM_WAIT", 0)
    return found


def _state(tmp_path, world, where=ATTEMPT, journaled=True):
    """A fenced FAILED task whose clone is gone, and the fake process's cwd under the runs."""
    journal = Journal(tmp_path / "journal.sqlite")
    ledger, task_id = _failed_task(tmp_path, unswept_attempt=ATTEMPT)
    runs = tmp_path / "runs"
    runs.mkdir()
    world.cwd = str(runs.resolve() / where)
    if journaled:
        journal.record(task_id, ATTEMPT, "DISPATCHED")
    return ledger, task_id, {"run_root": runs, "journal": journal}


def test_a_withheld_process_in_the_removed_clone_is_killed_before_the_takeover(tmp_path, world):
    ledger, task_id, known = _state(tmp_path, world)
    assert takeover.supersede(ledger, task_id, **known).status == "SUPERSEDED"
    assert world.signals == [signal.SIGKILL] and not world.alive


def test_one_that_refuses_the_kill_keeps_the_fence(tmp_path, world):
    ledger, task_id, known = _state(tmp_path, world)
    world.refuses = True
    with pytest.raises(TakeoverRefused, match="SURVIVORS_REMAIN.*kept by: .* cwd"):
        takeover.supersede(ledger, task_id, **known)
    assert ledger.get(task_id=task_id).status == "FAILED" and ledger.unswept_attempt(task_id)


def test_one_outside_the_clone_is_left_alone(tmp_path, world):
    ledger, task_id, known = _state(tmp_path, world, where="a1111111111111111")
    assert takeover.supersede(ledger, task_id, **known).status == "SUPERSEDED"
    assert not world.signals


def test_one_older_than_the_attempt_is_left_alone(tmp_path, world):
    ledger, task_id, known = _state(tmp_path, world)
    world.began = time.time() - 3600
    assert takeover.supersede(ledger, task_id, **known).status == "SUPERSEDED"
    assert not world.signals


def test_without_a_dispatch_time_nothing_is_killed_by_its_directory(tmp_path, world):
    ledger, task_id, known = _state(tmp_path, world, journaled=False)
    assert takeover.supersede(ledger, task_id, **known).status == "SUPERSEDED"
    assert not world.signals


@pytest.mark.parametrize(
    "name",
    ["", ".", "..", "../runs", "a1/../..", "a0123456789abcdef/x", "a0123456789abcdef\n", "/tmp"],
)
def test_an_id_that_is_not_an_attempts_names_no_directory(tmp_path, name):
    assert takeover._clone_scope(tmp_path, name, 1.0) == {}


def test_a_run_root_reached_through_a_link_is_named_by_its_real_path(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real")
    root = os.path.realpath(tmp_path / "real")
    assert takeover._clone_scope(tmp_path / "link", ATTEMPT, 1.0) == {
        "cwd_dirs": (os.path.join(root, ATTEMPT),),
        "cwd_roots": (root,),
        "cwd_since": 1.0,
    }


def test_a_link_left_in_place_of_the_clone_is_not_followed(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "runs").mkdir()
    (tmp_path / "runs" / ATTEMPT).symlink_to(tmp_path / "elsewhere")
    root = os.path.realpath(tmp_path / "runs")
    found = takeover._clone_scope(tmp_path / "runs", ATTEMPT, 1.0)
    assert found["cwd_dirs"] == (os.path.join(root, ATTEMPT),)


def test_intake_names_its_run_root(tmp_path, monkeypatch):
    seen = {}
    monkeypatch.setattr(takeover, "supersede", lambda *_a, **kw: seen.update(kw) or _Record)
    intake = Intake(tmp_path / "state")
    monkeypatch.setattr(Intake, "ledger", property(lambda _s: _Ledger))
    monkeypatch.setattr(Intake, "journal", property(lambda _s: None))
    monkeypatch.setattr(Intake, "config", lambda _s: {"agy_run_as_user": None})
    intake.supersede("task-1")
    assert seen["run_root"] == intake.run_root


class _Record:
    status, owner = "SUPERSEDED", "cairnwork"


class _Ledger:
    @staticmethod
    def get(**_kw):
        return _Record

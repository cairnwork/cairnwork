"""Process sweep, cleanup and close rules (39101629a7, b671fb1700, 13461cd210, 5566e5f5ef,
279c2267e8, c6615cacf4). Every process, pid and signal here is a stand-in: nothing is started."""

import io
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

FAST = settings(max_examples=20, deadline=None)
PIDS = st.integers(min_value=2, max_value=2**22)


@pytest.mark.parametrize("name", ["sleep", "a) Z (b", "x y"])
@FAST
@given(zombie=PIDS, alive=PIDS)
def test_a_zombie_is_not_listed_as_a_running_process(name, zombie, alive):
    from cairnwork import proc_linux

    if zombie == alive:
        alive += 1
    with tempfile.TemporaryDirectory() as proc:
        for pid, state in ((zombie, "Z"), (alive, "S")):
            base = Path(proc, str(pid))
            (base / "task" / str(pid)).mkdir(parents=True)
            stat = f"{pid} ({name}) {state} 1 {pid} {pid} 0 0\n"
            (base / "stat").write_text(stat)
            (base / "task" / str(pid) / "stat").write_text(stat)
            (base / "status").write_text("Uid:\t0\t0\t0\t0\n")
            (base / "environ").write_bytes(b"" if state == "Z" else b"A=1\0")
        rows = proc_linux._linux_processes(proc)
    assert rows is not None
    listed = {row[0] for row in rows}
    assert alive in listed
    assert zombie not in listed, "a zombie runs nothing and must not keep a cleanup open"


def _one_entry(monkeypatch, entry: str, flags: int) -> None:
    """KERN_PROCARGS2 shows one argument and one environment entry; csops reports ``flags``."""
    from cairnwork import proc_cwd

    path = b"/bin/x\0"
    raw = (1).to_bytes(4, "little") + path + b"\0" * (-len(path) % 8) + b"x\0"
    raw += entry.encode() + b"\0\0"

    def csops(_pid, _op, ref, _size):
        ref._obj.value = flags
        return 0

    monkeypatch.setattr(proc_cwd, "_MACOS", True)
    monkeypatch.setattr(proc_cwd, "_argmax", lambda: 4096)
    monkeypatch.setattr(proc_cwd, "_sysctl", lambda *_a: raw)
    monkeypatch.setattr(proc_cwd, "_system", lambda: SimpleNamespace(csops=csops))


# CS_PLATFORM_BINARY is 0x04000000; the other bits say nothing about it
@pytest.mark.parametrize("platform", [0x04000000, 0x04000001, 0x0400C001], ids=hex)
@pytest.mark.parametrize("ordinary", [0, 0x1, 0x4000, 0x20000001], ids=hex)
@settings(max_examples=3, deadline=None)
@given(entry=st.from_regex(r"[A-Z]{1,8}=[a-z0-9]{0,8}", fullmatch=True), pid=PIDS)
def test_one_entry_of_a_platform_binary_counts_as_withheld(platform, ordinary, entry, pid):
    from cairnwork import proc_cwd

    with pytest.MonkeyPatch.context() as patch:
        _one_entry(patch, entry, platform)
        assert proc_cwd.environment_withheld(pid) is True
        _one_entry(patch, entry, ordinary)  # an ordinary program keeps the buffer's answer
        assert proc_cwd.environment_withheld(pid) is False


@pytest.mark.parametrize("flags", [0, 0x1, 0x04000000, 0x04000001], ids=hex)
@given(pid=PIDS)
def test_no_entry_at_all_counts_as_withheld_platform_binary_or_not(flags, pid):
    from cairnwork import proc_cwd

    with pytest.MonkeyPatch.context() as patch:
        _one_entry(patch, "", flags)  # an empty entry is the terminator: zero environment entries
        assert proc_cwd.environment_withheld(pid) is True


def _fake_table(patch, where: str, started) -> list:
    """One process of ours with a hidden environment, sitting in ``where``."""
    from cairnwork import proc_cwd

    signalled: list = []
    patch.setattr(proc_cwd, "_MACOS", True)
    patch.setattr(proc_cwd, "_started", started, raising=False)
    patch.setattr(proc_cwd, "environment_withheld", lambda _pid: True)
    patch.setattr(proc_cwd, "cwd_of", lambda _pid: where)
    patch.setattr(proc_cwd.os, "kill", lambda pid, sig: signalled.append((pid, sig)))
    return signalled


@pytest.mark.parametrize("leaf", ["run", "a-v1", "work tree"])
@FAST
@given(pid=PIDS)
def test_nothing_is_signalled_in_a_directory_with_no_declared_run_root(leaf, pid):
    from cairnwork import proc_cwd

    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        where = os.path.realpath(os.path.join(top, leaf))
        os.mkdir(where)
        signalled = _fake_table(patch, where, lambda _pid: b"\1" * 16)
        rows = [(pid, pid, os.getuid(), set())]
        killed, denied, _vanished = proc_cwd.kill_withheld_in(rows, [where], os.getuid())
        assert signalled == [], "a sweep with no declared run root must kill nothing"
        assert (killed, denied) == ([], [])


@FAST
@given(pid=PIDS, first=st.integers(1, 2**40), step=st.integers(1, 1000))
def test_a_pid_whose_start_time_changed_is_left_alone(pid, first, step):
    from cairnwork import proc_cwd

    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        root = os.path.realpath(top)
        where = os.path.join(root, "run")
        os.mkdir(where)
        times = [n.to_bytes(16, "little") for n in (first, first + step)]
        signalled = _fake_table(patch, where, lambda _pid: times.pop(0))
        extra: dict[str, Any] = {}
        if hasattr(proc_cwd, "scope"):  # #1849: the root is declared, any start time counts
            extra = {"roots": (root,), "since": 0.0}
        rows = [(pid, pid, os.getuid(), set())]
        proc_cwd.kill_withheld_in(rows, [where], os.getuid(), **extra)
        assert signalled == [], "the pid may be another process by now"


class _Stream(io.BytesIO):
    pass


@settings(max_examples=8, deadline=None)
@given(code=st.integers(0, 125))
def test_a_pipe_still_being_read_is_reported_and_not_closed(code):
    from cairnwork import confined, survivor_argv

    stream = _Stream()
    process = SimpleNamespace(pid=2**22 - 1, stdout=stream, returncode=code)
    process.wait = lambda timeout=None: code
    stuck = SimpleNamespace(start=lambda: None, join=lambda timeout=None: None)
    stuck.is_alive = lambda: True
    fake = SimpleNamespace(
        Popen=lambda *_a, **_k: process, PIPE=-1, STDOUT=-2, DEVNULL=-3,
        TimeoutExpired=subprocess.TimeoutExpired,
    )  # fmt: skip
    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        patch.setattr(confined, "subprocess", fake)
        patch.setattr(confined, "threading", SimpleNamespace(Thread=lambda *_a, **_k: stuck))
        patch.setattr(confined, "_wait_unreaped", lambda *_a: True, raising=False)
        patch.setattr(confined, "_kill_group", lambda _pgid: True)
        patch.setattr(confined, "_sweep_survivors", lambda *_a: survivor_argv.Survivors(0))
        env = {confined.RUN_TOKEN_VAR: "t"}
        out = confined.execute(["x"], None, env, 5, Path(top, "log"))
    assert not stream.closed, "closing a pipe the copier still reads blocks the run"
    assert int(out[2]) == 1
    assert "output copier still reading" in out[2].reasons


def _refuse_thread(message: str):
    def thread(*_a, **_k):
        raise RuntimeError(message)

    return thread


@settings(max_examples=8, deadline=None)
@given(message=st.text(alphabet="abc ", min_size=1, max_size=12))
def test_agy_closes_its_pipes_and_log_when_the_reader_thread_cannot_start(message):
    from cairnwork.workers import agy

    process = SimpleNamespace(stdin=None, stdout=_Stream(), stderr=None, pid=2**22 - 1)
    logs: list = []
    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        work = Path(top, "attempt-p8")
        work.mkdir()
        real = os.fdopen
        patch.setattr(agy.os, "fdopen", lambda *a, **k: logs.append(real(*a, **k)) or logs[-1])
        patch.setattr(agy.shutil, "which", lambda _name: "/nonexistent/agy")
        patch.setattr(agy.subprocess, "Popen", lambda *_a, **_k: process)
        patch.setattr(agy, "threading", SimpleNamespace(Thread=_refuse_thread(message)))
        patch.setattr(agy, "_stop", lambda *_a, **_k: (False, None, 0))
        task = SimpleNamespace(title="t", instructions="i", allowed_files=("a.py",))
        with pytest.raises(RuntimeError) as raised:
            agy.AgyWorker().run(work, task)
        assert str(raised.value) == message
        assert process.stdout.closed, "the process pipe was left open"
        assert [log.closed for log in logs] == [True], "the worker log was left open"


@pytest.mark.parametrize("number", [5, 9, 28])
def test_report_channel_closes_the_report_when_the_nonce_close_fails(number):
    from cairnwork import report_channel

    def fail(_fd):
        raise OSError(number, "close failed")

    channel = object.__new__(report_channel.GuardChannel)
    report = _Stream()
    channel.__dict__.update(_nonce_read=10**6, _report=report, _collected=_Stream())
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(report_channel.os, "close", fail)
        with pytest.raises(OSError, match="close failed"):
            channel.close()
    assert report.closed, "the report file leaked"


@pytest.mark.parametrize("number", [5, 9, 32])
def test_deny_channel_still_ends_the_group_when_the_control_pipe_fails(number):
    from cairnwork import deny_channel

    calls: list = []

    def close():
        raise OSError(number, "broken control pipe")

    proc = SimpleNamespace(
        stdin=SimpleNamespace(closed=False, close=close),
        poll=lambda: None,
        terminate=lambda: calls.append("terminate"),
        kill=lambda: calls.append("kill"),
        wait=lambda timeout=None: 0,
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(deny_channel, "_end_group", lambda _proc: calls.append("end_group"))
        with pytest.raises(OSError, match="broken control pipe"):
            deny_channel._stop(proc)
    assert calls == ["terminate", "end_group"], "the watchdog was left running"

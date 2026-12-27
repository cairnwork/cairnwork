"""A killed sandbox is counted only after its namespace init exited; an escaped process still is."""

import os
import secrets
import subprocess
import sys
import time
from typing import Any

import pytest

from cairnwork import confined, proc_ns

PIDFD_OPEN: Any = getattr(os, "pidfd_open", None)


def status(proc, pid, ppid, nspid):
    (proc / str(pid)).mkdir()
    (proc / str(pid) / "status").write_text(f"Name:\tx\nPPid:\t{ppid}\nNSpid:\t{nspid}\n")


def test_only_namespace_inits_below_the_leader_are_held(tmp_path):
    status(tmp_path, 100, 1, "100")  # the leader (bwrap monitor)
    status(tmp_path, 101, 100, "101\t1")  # its namespace init
    status(tmp_path, 102, 101, "102\t2")  # the command: covered by the init
    status(tmp_path, 103, 100, "103")  # an ordinary child (an escapee): never waited for
    status(tmp_path, 200, 1, "200\t1")  # another run's init
    status(tmp_path, 300, 100, "1")  # one pid level only: our own namespace, not one below it
    assert proc_ns.namespace_inits(100, str(tmp_path)) == [101]


@pytest.mark.skipif(PIDFD_OPEN is None, reason="needs Linux pidfd")
def test_await_exit_returns_only_after_the_process_exited():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(0.5)"])
    fd = PIDFD_OPEN(child.pid)
    start = time.monotonic()
    proc_ns.await_exit([fd])
    assert time.monotonic() - start >= 0.3 and child.wait(timeout=5) == 0


# the escaped process holds no pipe: else the copier's own check would count it, not the sweep
ESCAPE = (
    "import subprocess, sys, time\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
    " start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "open(sys.argv[1], 'w').close()\n"
    "time.sleep(60)\n"
)


def test_an_escaped_process_is_still_counted_when_the_run_is_stopped(tmp_path):
    flag = tmp_path / "started"
    env = {**os.environ, confined.RUN_TOKEN_VAR: secrets.token_hex(16)}
    _, timed_out, survivors = confined.execute(
        [sys.executable, "-c", ESCAPE, str(flag)], tmp_path, env, 60, tmp_path / "log",
        stop=flag.exists, scope_roots=(tmp_path.parent,),
    )  # fmt: skip
    assert not timed_out and survivors == 1


BRIEF = ESCAPE.replace("time.sleep(60)'],", "time.sleep(2)'],").replace(
    "subprocess.Popen(", "p = subprocess.Popen("
).replace("open(sys.argv[1], 'w').close()", "open(sys.argv[1], 'w').write(str(p.pid))")  # fmt: skip


@pytest.mark.skipif(PIDFD_OPEN is None, reason="needs Linux pidfd")
@pytest.mark.parametrize("held", [True, False])
def test_the_count_starts_only_after_the_sandbox_is_gone(tmp_path, monkeypatch, held):
    # a process that ends by itself soon after the stop stands in for the dying sandbox
    flag = tmp_path / "started"
    env = {**os.environ, confined.RUN_TOKEN_VAR: secrets.token_hex(16)}
    monkeypatch.setattr(
        proc_ns, "namespace_inits", lambda root: [int(flag.read_text())] if held else []
    )
    _, timed_out, survivors = confined.execute(
        [sys.executable, "-c", BRIEF, str(flag)], tmp_path, env, 60, tmp_path / "log",
        stop=lambda: flag.exists() and bool(flag.read_text()), scope_roots=(tmp_path.parent,),
    )  # fmt: skip
    assert not timed_out and survivors == (0 if held else 1)


BOTH = BRIEF.replace(
    "p = subprocess.Popen(",
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],"
    " start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"
    "p = subprocess.Popen(",
)


@pytest.mark.skipif(PIDFD_OPEN is None, reason="needs Linux pidfd")
def test_waiting_for_the_sandbox_does_not_excuse_an_escaped_process(tmp_path, monkeypatch):
    flag = tmp_path / "started"
    env = {**os.environ, confined.RUN_TOKEN_VAR: secrets.token_hex(16)}
    monkeypatch.setattr(proc_ns, "namespace_inits", lambda root: [int(flag.read_text())])
    _, timed_out, survivors = confined.execute(
        [sys.executable, "-c", BOTH, str(flag)], tmp_path, env, 60, tmp_path / "log",
        stop=lambda: flag.exists() and bool(flag.read_text()), scope_roots=(tmp_path.parent,),
    )  # fmt: skip
    assert not timed_out and survivors == 1


def test_an_interrupt_while_looking_for_inits_still_kills_the_group(tmp_path, monkeypatch):
    seen = []

    def interrupted(root):
        seen.append(root)
        raise KeyboardInterrupt

    monkeypatch.setattr(proc_ns, "hold_inits", interrupted)
    env = {**os.environ, confined.RUN_TOKEN_VAR: secrets.token_hex(16)}
    with pytest.raises(KeyboardInterrupt):
        confined.execute(
            [sys.executable, "-c", "import time; time.sleep(60)"], tmp_path, env, 60,
            tmp_path / "log", stop=lambda: True, scope_roots=(tmp_path.parent,),
        )  # fmt: skip
    with pytest.raises(ProcessLookupError):
        os.killpg(seen[0], 0)


@pytest.mark.skipif(PIDFD_OPEN is None, reason="needs Linux pidfd")
def test_the_wait_is_bounded_and_closes_its_descriptors():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        fd = PIDFD_OPEN(child.pid)
        proc_ns.await_exit([fd], 0.2)
        assert child.poll() is None
        with pytest.raises(OSError):
            os.fstat(fd)
    finally:
        child.kill()
        child.wait()

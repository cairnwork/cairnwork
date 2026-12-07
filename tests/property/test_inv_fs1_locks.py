# ruff: noqa: E501, BLE001
# Sources: CC-001 runlock.py:73-87; CC-002 runlock.py:78-82; CC-003 runlock.py:53-65,42-50; CC-004 runlock.py:1-18; CC-005 runlock.py:42-50,10-12; CC-006 runlock.py:44,76; CC-007 lock_queue.py:75-94,120-128; CC-008 lock_queue.py:104-128; CC-009 lock_queue.py:75-94; CC-010 lock_queue.py:97-142; CC-011 lock_queue.py:51-72,119; CC-012 verifier_account.py:361-398; CC-013 verifier_account.py:370-386,392-394; CC-014 verifier_account.py:366-368
"""Invariants for run lock, ticket queue and verifier account lock.

Files / processes / threads: these tests search for counterexamples (NO_CEX_FOUND or
COUNTEREXAMPLE only), they prove nothing. Helper processes are bounded and killed by group.
"""

import os
import random
import signal
import threading
import time
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import finish, reap_children, spawn, tmpdir  # noqa: F401

from cairnwork import lock_queue, runlock

_REAL_GETPID = os.getpid
_FAKE = threading.local()


@pytest.fixture
def fake_pids(monkeypatch):
    """lock_queue names a ticket <number>.<pid>; threads get distinct fake pids so a test can
    find its own ticket. Other threads still see the real pid."""
    monkeypatch.setattr(os, "getpid", lambda: getattr(_FAKE, "pid", None) or _REAL_GETPID())
    yield
    _FAKE.pid = None


def _warm(queue):
    """Create the queue dir and its .alloc file sequentially. On macOS a burst of first-time
    O_CREAT of .alloc from several threads/processes can fail with ENOENT (COUNTEREXAMPLE
    CC-008c below), which would mask every other queue invariant tested here."""
    with lock_queue.ticket(queue, time.monotonic() + 10):
        pass


def _own_number(queue, fake_pid):
    for p in os.listdir(queue):
        if p[:20].isdigit() and p.endswith(f".{fake_pid}"):
            return int(p[:20])
    raise AssertionError("own ticket not found")


# ---------------------------------------------------------------- run lock


@settings(max_examples=12)
@given(seed=st.integers(0, 2**31), threads=st.integers(2, 5))
def test_cc_001_exclusive_never_coexists_with_shared(monkeypatch, seed, threads):
    """CC-001: while a thread holds the exclusive lock nobody holds a shared one, and an
    exclusive entry sees zero shared holders; runlock.py:73-87. Concurrent random open/close."""
    monkeypatch.setattr(runlock, "SHARED_WAIT_SECONDS", 5.0)
    errors, lock = [], threading.Lock()
    state = {"shared": 0, "excl": False}

    def worker(idx):
        rng = random.Random(seed * 31 + idx)
        try:
            for _ in range(20):
                if rng.random() < 0.6:
                    fd = runlock.shared_fd(ledger)
                    with lock:
                        if state["excl"]:
                            errors.append("shared acquired while exclusive held")
                        state["shared"] += 1
                    time.sleep(rng.random() * 0.002)
                    with lock:
                        state["shared"] -= 1
                    os.close(fd)
                else:
                    try:
                        with runlock.held(ledger, exclusive=True):
                            with lock:
                                if state["shared"]:
                                    errors.append("exclusive entered with shared holders")
                                state["excl"] = True
                            time.sleep(rng.random() * 0.002)
                            with lock:
                                state["excl"] = False
                    except runlock.RunLockBusy:
                        pass
        except BaseException as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with tmpdir() as root:
        ledger = root / "ledger"
        pool = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join(timeout=30)
        assert not any(t.is_alive() for t in pool), "worker thread hung"
    assert not errors, errors


@settings(max_examples=10)
@given(count=st.integers(1, 5))
def test_cc_001b_exclusive_rejected_while_shared_locks_are_held(count):
    """CC-001: exclusive recovery is refused while any shared holder exists and works after the
    last one closes; runlock.py:73-87."""
    with tmpdir() as root:
        ledger = root / "ledger"
        fds = [runlock.shared_fd(ledger) for _ in range(count)]
        try:
            for fd in list(fds):
                with pytest.raises(runlock.RunLockBusy):
                    with runlock.held(ledger, exclusive=True):
                        pytest.fail("exclusive entered while shared holders exist")
                os.close(fd)
                fds.remove(fd)
        finally:
            for fd in fds:
                os.close(fd)
        with runlock.held(ledger, exclusive=True):
            pass


def test_cc_002_exclusive_lock_does_not_wait(tmp_path):
    """CC-002: a busy exclusive request fails immediately; runlock.py:78-82. A second process
    holds the lock (cross-process, not only cross-fd)."""
    ledger = tmp_path / "ledger"
    holder = spawn(
        "import fcntl,time;fd=os.open(sys.argv[1]+'.lock',os.O_RDWR|os.O_CREAT,0o600);"
        "fcntl.flock(fd,fcntl.LOCK_SH);print('r',flush=True);time.sleep(30)",
        str(ledger),
    )
    started = time.monotonic()
    with pytest.raises(runlock.RunLockBusy):
        with runlock.held(ledger, exclusive=True):
            pass
    assert time.monotonic() - started < 0.5
    os.killpg(holder.pid, signal.SIGKILL)


def test_cc_003_shared_timeout_closes_open_descriptor(tmp_path, monkeypatch):
    """CC-003: shared timeout raises without leaking its fd; runlock.py:53-65,42-50."""
    ledger = tmp_path / "ledger"
    with runlock.held(ledger, exclusive=True):
        before = len(os.listdir("/dev/fd"))
        for wait in (0, 0.02, 0.05):
            monkeypatch.setattr(runlock, "SHARED_WAIT_SECONDS", wait)
            with pytest.raises(runlock.RunLockBusy):
                runlock.shared_fd(ledger)
        assert len(os.listdir("/dev/fd")) == before


@settings(max_examples=8)
@given(delay=st.floats(0.0, 0.05), mode=st.sampled_from(["shared", "exclusive"]))
def test_cc_004_killed_holder_leaves_no_stale_lock(delay, mode):
    """CC-004: a SIGKILLed holder never leaves a stale lock; the next exclusive succeeds at
    once, no PID involved; runlock.py:1-18."""
    flag = "LOCK_SH" if mode == "shared" else "LOCK_EX"
    with tmpdir() as root:
        ledger = root / "ledger"
        holder = spawn(
            "import fcntl,time;fd=os.open(sys.argv[1]+'.lock',os.O_RDWR|os.O_CREAT,0o600);"
            f"fcntl.flock(fd,fcntl.{flag});print('r',flush=True);time.sleep(30)",
            str(ledger),
        )
        with pytest.raises(runlock.RunLockBusy):
            with runlock.held(ledger, exclusive=True):
                pass
        time.sleep(delay)
        os.killpg(holder.pid, signal.SIGKILL)
        finish(holder, 10)
        with runlock.held(ledger, exclusive=True):
            pass


@pytest.mark.parametrize("how", ["default", "close_fds_false", "pass_fds"])
def test_cc_005_child_inherits_lock_only_through_pass_fds(tmp_path, how):
    """CC-005: a child holds the run lock only when shared_fd's fd is passed explicitly
    (pass_fds); fds are non-inheritable by default even with close_fds=False; runlock.py:42-50,10-12."""
    import subprocess
    import sys

    ledger = tmp_path / "ledger"
    fd = runlock.shared_fd(ledger)
    kwargs = {"pass_fds": (fd,)} if how == "pass_fds" else {}
    if how == "close_fds_false":
        kwargs["close_fds"] = False  # pyright: ignore[reportArgumentType]
    child = subprocess.Popen(  # pyright: ignore[reportCallIssue]
        [sys.executable, "-S", "-c", "import time;time.sleep(20)"],
        start_new_session=True,
        **kwargs,  # pyright: ignore[reportArgumentType]
    )
    try:
        os.close(fd)
        if how == "pass_fds":
            with pytest.raises(runlock.RunLockBusy):
                with runlock.held(ledger, exclusive=True):
                    pass
        else:
            with runlock.held(ledger, exclusive=True):
                pass
    finally:
        os.killpg(child.pid, signal.SIGKILL)
        child.wait(timeout=10)
    with runlock.held(ledger, exclusive=True):
        pass


@settings(max_examples=10)
@given(kind=st.sampled_from(["shared", "exclusive"]), payload=st.binary(max_size=8))
def test_cc_006_lock_symlink_is_refused(kind, payload):
    """CC-006: lock open refuses symlinks and creates/locks nothing at the target; runlock.py:44,76."""
    with tmpdir() as root:
        ledger = root / "ledger"
        target = root / "target"
        (root / "ledger.lock").symlink_to(target)
        with pytest.raises(OSError):
            if kind == "shared":
                runlock.shared_fd(ledger)
            else:
                with runlock.held(ledger, exclusive=True):
                    pass
        assert not target.exists()
        target.write_bytes(payload)
        with pytest.raises(OSError):
            runlock.shared_fd(ledger)
        assert target.read_bytes() == payload


# ---------------------------------------------------------------- ticket queue


@settings(max_examples=8)
@given(seed=st.integers(0, 2**31), waiters=st.integers(2, 6))
def test_cc_007_tickets_are_granted_in_ticket_order(fake_pids, seed, waiters):
    """CC-007: waiters are admitted (is_my_turn true) in strictly increasing ticket order,
    nobody jumps the queue; lock_queue.py:75-94,120-128. Random start delays and hold times."""
    admitted, errors, lock = [], [], threading.Lock()

    def waiter(idx):
        rng = random.Random(seed + idx)
        _FAKE.pid = 100000 + idx
        time.sleep(rng.random() * 0.03)
        try:
            with lock_queue.ticket(queue, time.monotonic() + 20) as my_turn:
                number = _own_number(queue, _FAKE.pid)
                while not my_turn():
                    time.sleep(0.001)
                    if time.monotonic() > give_up:
                        raise AssertionError("never admitted")
                with lock:
                    admitted.append(number)
                time.sleep(rng.random() * 0.01)
        except BaseException as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with tmpdir() as root:
        queue = root / "q"
        give_up = time.monotonic() + 25
        pool = [threading.Thread(target=waiter, args=(i,), daemon=True) for i in range(waiters)]
        # A gate ticket held by the main thread keeps the queue non-empty, so numbers are never
        # reused sequentially (an empty queue restarts at 1, which broke the first version).
        with lock_queue.ticket(queue, time.monotonic() + 20):
            for t in pool:
                t.start()
            end = time.monotonic() + 20
            while (
                time.monotonic() < end
                and sum(1 for p in os.listdir(queue) if p[:20].isdigit()) < waiters + 1
            ):
                time.sleep(0.002)
        for t in pool:
            t.join(timeout=30)
        assert not any(t.is_alive() for t in pool)
    assert not errors, errors
    assert len(admitted) == waiters
    assert admitted == sorted(admitted) and len(set(admitted)) == waiters


@settings(max_examples=10)
@given(waiters=st.integers(2, 7))
def test_cc_008_live_tickets_never_share_a_number(fake_pids, waiters):
    """CC-008: tickets alive at the same time never carry the same number (sequential reuse of a
    number after release is allowed: an empty queue restarts at 1, which the original draft
    wrongly flagged); lock_queue.py:104-128."""
    numbers, errors, lock = [], [], threading.Lock()
    barrier = threading.Barrier(waiters, timeout=20)

    def waiter(idx):
        _FAKE.pid = 200000 + idx
        try:
            with lock_queue.ticket(queue, time.monotonic() + 20):
                with lock:
                    numbers.append(_own_number(queue, _FAKE.pid))
                barrier.wait()  # every ticket is live at once
        except BaseException as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with tmpdir() as root:
        queue = root / "q"
        _warm(queue)
        pool = [threading.Thread(target=waiter, args=(i,), daemon=True) for i in range(waiters)]
        for t in pool:
            t.start()
        for t in pool:
            t.join(timeout=30)
        assert not any(t.is_alive() for t in pool)
    assert not errors, errors
    assert len(numbers) == waiters and len(set(numbers)) == waiters


_TICKET_CHILD = (
    "from pathlib import Path;from cairnwork import lock_queue;import time;q=Path(sys.argv[1]);"
    "go=Path(sys.argv[2]);print('r',flush=True)\n"
    "while not go.exists(): time.sleep(0.001)\n"
    "with lock_queue.ticket(q,time.monotonic()+20):\n"
    "    print([p for p in os.listdir(q) if p[:20].isdigit() and p.endswith('.'+str(os.getpid()))][0][:20],flush=True)\n"
    "    time.sleep(0.4)\n"
)


def test_cc_008_processes_never_share_a_number(tmp_path):
    """CC-008 (multi-process): four processes release the start gate together and hold their tickets
    for 0.4 s; their numbers are all different; lock_queue.py:104-128."""
    queue, go = tmp_path / "q", tmp_path / "go"
    _warm(queue)  # fresh-queue creation race is CC-008c
    kids = [spawn(_TICKET_CHILD, str(queue), str(go)) for _ in range(4)]
    go.write_text("go")
    numbers = []
    for kid in kids:
        line = kid.stdout.readline()  # pyright: ignore[reportOptionalMemberAccess]
        assert line, "child produced no ticket"
        numbers.append(int(line))
        assert finish(kid, 20) == 0
    assert len(set(numbers)) == 4


# ---------------------------------------------------------------- verifier account lock

_ACCOUNT_CHILD = (
    "from pathlib import Path;from cairnwork.verifier_account import VerifierAccount;import time,random\n"
    "root=Path(sys.argv[1]);acct=VerifierAccount(root=root);print('r',flush=True)\n"
    "while not (root/'go').exists(): time.sleep(0.001)\n"
    "for _ in range(4):\n"
    "    with acct.exclusive(timeout=40):\n"
    "        fd=os.open(root/'inside',os.O_WRONLY|os.O_CREAT|os.O_EXCL)\n"
    "        time.sleep(random.random()*0.01);os.close(fd);os.unlink(root/'inside')\n"
)


# ---------------------------------------------------------------- CC-008c: fresh-queue race


def repro_cc_008c():
    """Minimal repro: several threads enter lock_queue.ticket on a brand-new queue directory.
    Run: PYTHONPATH=src python -c "import sys;sys.path.insert(0,'tests/property');
    import test_inv_fs1_locks as t;print(t.repro_cc_008c())"  -> a list of errors (ENOENT '.alloc')."""
    import tempfile

    errs = []
    for _ in range(10):
        q = Path(tempfile.mkdtemp()) / "q"

        def go(q=q):
            try:
                with lock_queue.ticket(q, time.monotonic() + 10):
                    pass
            except BaseException as exc:  # noqa: BLE001
                errs.append(repr(exc))

        pool = [threading.Thread(target=go) for _ in range(4)]
        for t in pool:
            t.start()
        for t in pool:
            t.join()
        if errs:
            break
    return errs

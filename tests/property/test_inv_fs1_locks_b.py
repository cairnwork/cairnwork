# ruff: noqa: E501, BLE001
# Sources: CC-001 runlock.py:73-87; CC-002 runlock.py:78-82; CC-003 runlock.py:53-65,42-50; CC-004 runlock.py:1-18; CC-005 runlock.py:42-50,10-12; CC-006 runlock.py:44,76; CC-007 lock_queue.py:75-94,120-128; CC-008 lock_queue.py:104-128; CC-009 lock_queue.py:75-94; CC-010 lock_queue.py:97-142; CC-011 lock_queue.py:51-72,119; CC-012 verifier_account.py:361-398; CC-013 verifier_account.py:370-386,392-394; CC-014 verifier_account.py:366-368
"""Invariants for run lock, ticket queue and verifier account lock.

Files / processes / threads: these tests search for counterexamples (NO_CEX_FOUND or
COUNTEREXAMPLE only), they prove nothing. Helper processes are bounded and killed by group.
"""

import math
import os
import random
import signal
import sys
import threading
import time
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from inv_fs0_common import finish, reap_children, spawn, tmpdir  # noqa: F401

from cairnwork import lock_queue
from cairnwork.verifier_account import AccountBusy, VerifierAccount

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


_TICKET_CHILD = (
    "from pathlib import Path;from cairnwork import lock_queue;import time;q=Path(sys.argv[1]);"
    "go=Path(sys.argv[2]);print('r',flush=True)\n"
    "while not go.exists(): time.sleep(0.001)\n"
    "with lock_queue.ticket(q,time.monotonic()+20):\n"
    "    print([p for p in os.listdir(q) if p[:20].isdigit() and p.endswith('.'+str(os.getpid()))][0][:20],flush=True)\n"
    "    time.sleep(0.4)\n"
)


def test_cc_009_dead_holder_does_not_block_successor(tmp_path):
    """CC-009: a successor is admitted soon after its predecessor's process is SIGKILLed while
    holding its ticket (flock released by the kernel); lock_queue.py:75-94."""
    queue = tmp_path / "q"
    holder = spawn(
        "from pathlib import Path;from cairnwork import lock_queue;import time\n"
        "with lock_queue.ticket(Path(sys.argv[1]),time.monotonic()+20):\n"
        "    print('r',flush=True);time.sleep(30)\n",
        str(queue),
    )
    with lock_queue.ticket(queue, time.monotonic() + 20) as my_turn:
        assert not my_turn()  # predecessor alive: queue order is respected
        time.sleep(0.05)
        assert not my_turn()
        os.killpg(holder.pid, signal.SIGKILL)
        finish(holder, 10)
        deadline = time.monotonic() + 3
        while not my_turn():
            assert time.monotonic() < deadline, "successor still blocked by a dead holder"
            time.sleep(0.005)
    assert not [p for p in os.listdir(queue) if p[:20].isdigit()]


@settings(max_examples=12)
@given(stage=st.sampled_from(["alloc_flock", "tmp_flock", "rename", "timeout", "body"]))
def test_cc_010_every_exit_cleans_ticket_and_temporary_files(monkeypatch, stage):
    """CC-010: whatever way ticket() ends (error at any allocation step, timeout, error in the
    body) it leaves no ticket and no .tmp- file; lock_queue.py:97-142."""
    import fcntl as real

    with tmpdir() as root, monkeypatch.context() as mp:
        queue = root / "q"
        holder = None
        if stage in ("alloc_flock", "tmp_flock"):
            calls = {"n": 0}
            target = 1 if stage == "alloc_flock" else 2

            def flock(fd, op):
                calls["n"] += 1
                if calls["n"] == target:
                    raise OSError("injected flock failure")
                return real.flock(fd, op)

            mp.setattr(lock_queue.fcntl, "flock", flock)
        elif stage == "rename":

            def boom(*a, **k):
                raise OSError("injected")

            mp.setattr(lock_queue.os, "rename", boom)
        elif stage == "timeout":
            os.close(lock_queue._open_queue(queue))
            holder = os.open(queue / ".alloc", os.O_RDWR | os.O_CREAT, 0o600)
            real.flock(holder, real.LOCK_EX)
        expected = {
            "alloc_flock": OSError,
            "tmp_flock": OSError,
            "rename": OSError,
            "timeout": lock_queue.TicketTimeout,
            "body": RuntimeError,
        }[stage]
        try:
            with pytest.raises(expected):
                with lock_queue.ticket(
                    queue, time.monotonic() + (0.05 if stage == "timeout" else 5)
                ):
                    raise RuntimeError("body error")
        finally:
            if holder is not None:
                os.close(holder)
        left = [p for p in os.listdir(queue) if p.startswith(".tmp-") or p[:20].isdigit()]
        assert not left, left


def test_cc_011_reclaim_only_unlocked_temporaries(tmp_path):
    """CC-011: _reclaim_temporary (called with .alloc held) deletes stale .tmp- files but never a
    flock-held one (a live allocator's); lock_queue.py:51-72,119."""
    import fcntl

    queue = tmp_path / "q"
    dfd = lock_queue._open_queue(queue)
    try:
        live = os.open(queue / ".tmp-live", os.O_RDWR | os.O_CREAT, 0o600)
        fcntl.flock(live, fcntl.LOCK_EX)
        (queue / ".tmp-stale").write_text("")
        os.mkfifo(queue / ".tmp-fifo")
        (queue / "keep-me").write_text("")
        lock_queue._reclaim_temporary(dfd)
        assert sorted(os.listdir(queue)) == [".tmp-live", "keep-me"]
        os.close(live)
    finally:
        os.close(dfd)


@settings(max_examples=6)
@given(seed=st.integers(0, 2**31), threads=st.integers(2, 4))
def test_cc_011b_concurrent_allocation_survives_reclaim(fake_pids, seed, threads):
    """CC-011: while allocators run concurrently and a chaos thread drops stale .tmp- files, no
    allocator fails (its own temporary is never reclaimed); lock_queue.py:51-72,119."""
    errors, stop = [], threading.Event()

    def allocator(idx):
        _FAKE.pid = 300000 + idx
        rng = random.Random(seed + idx)
        try:
            for _ in range(15):
                with lock_queue.ticket(queue, time.monotonic() + 20):
                    time.sleep(rng.random() * 0.002)
        except BaseException as exc:  # noqa: BLE001
            errors.append(repr(exc))

    def chaos():
        n = 0
        while not stop.is_set():
            n += 1
            try:
                (queue / f".tmp-stale{n}").write_text("")
            except OSError:
                pass
            time.sleep(0.001)

    with tmpdir() as root:
        queue = root / "q"
        _warm(queue)
        pool = [threading.Thread(target=allocator, args=(i,), daemon=True) for i in range(threads)]
        noise = threading.Thread(target=chaos, daemon=True)
        noise.start()
        for t in pool:
            t.start()
        for t in pool:
            t.join(timeout=40)
        stop.set()
        noise.join(timeout=5)
        assert not any(t.is_alive() for t in pool)
    assert not errors, errors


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


def test_cc_012_account_lock_has_one_holder_across_processes(tmp_path):
    """CC-012: three processes x four entries compete for VerifierAccount.exclusive; the critical
    section is an O_EXCL marker file, so a second holder would fail; verifier_account.py:361-398."""
    with VerifierAccount(root=tmp_path).exclusive(timeout=10):  # warm the queue (see CC-008c)
        pass
    kids = [spawn(_ACCOUNT_CHILD, str(tmp_path), timeout=30) for _ in range(3)]
    (tmp_path / "go").write_text("go")
    assert [finish(k, 60) for k in kids] == [0, 0, 0]


@settings(max_examples=6)
@given(seed=st.integers(0, 2**31))
def test_cc_012b_account_lock_has_one_holder_across_threads(seed):
    """CC-012: threads compete for exclusive(); the in-section counter never exceeds one;
    verifier_account.py:361-398."""
    state = {"in": 0, "max": 0, "done": 0}
    lock, errors = threading.Lock(), []

    def worker(idx):
        rng = random.Random(seed + idx)
        try:
            for _ in range(4):
                with VerifierAccount(root=root).exclusive(timeout=30):
                    with lock:
                        state["in"] += 1
                        state["max"] = max(state["max"], state["in"])
                    time.sleep(rng.random() * 0.003)
                    with lock:
                        state["in"] -= 1
                        state["done"] += 1
        except BaseException as exc:  # noqa: BLE001
            errors.append(repr(exc))

    with tmpdir() as root:
        with VerifierAccount(root=root).exclusive(timeout=10):  # warm the queue (see CC-008c)
            pass
        pool = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(4)]
        for t in pool:
            t.start()
        for t in pool:
            t.join(timeout=60)
        assert not any(t.is_alive() for t in pool)
    assert not errors, errors
    assert state["max"] == 1 and state["done"] == 16


@given(
    timeout=st.one_of(
        st.just(math.nan),
        st.just(math.inf),
        st.just(-math.inf),
        st.floats(max_value=-1e-9, allow_nan=False),
    )
)
def test_cc_013_account_rejects_invalid_timeouts(timeout):
    """CC-013: a lock timeout must be finite and >= 0, otherwise ValueError (0 itself is valid and
    means 'try once': the original draft wrongly demanded ValueError for 0.0);
    verifier_account.py:370-386,392-394."""
    with tmpdir() as root:
        with pytest.raises(ValueError):
            with VerifierAccount(root=root).exclusive(timeout=timeout):
                pytest.fail("invalid timeout acquired lock")


@settings(max_examples=10)
@given(timeout=st.sampled_from([0.0, 0.01, 0.05]), busy=st.booleans())
def test_cc_013b_account_timeout_is_busy_not_hang(timeout, busy):
    """CC-013: valid timeouts (including 0) either acquire a free lock or raise AccountBusy quickly;
    verifier_account.py:370-386,392-394."""
    with tmpdir() as root:
        account = VerifierAccount(root=root)
        if not busy:
            with account.exclusive(timeout=timeout):
                pass
            return
        with account.exclusive(timeout=5):
            started = time.monotonic()
            with pytest.raises(AccountBusy):
                with account.exclusive(timeout=timeout):
                    pytest.fail("acquired a held lock")
            assert time.monotonic() - started < 2


def test_cc_014_account_lock_is_not_reentrant(tmp_path):
    """CC-014: nested acquisition times out instead of acquiring recursively; verifier_account.py:366-368."""
    account = VerifierAccount(root=tmp_path)
    with account.exclusive(timeout=0.1):
        started = time.monotonic()
        with pytest.raises(AccountBusy):
            with account.exclusive(timeout=0.1):
                pytest.fail("nested exclusive acquisition succeeded")
        assert time.monotonic() - started < 3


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


@pytest.mark.xfail(
    sys.platform
    == "darwin",  # CI Linux runners do not reproduce the race (XPASS), so only macOS is expected to fail
    strict=False,  # racy: the race is probabilistic, a macOS run can XPASS (run 47825117003)
    reason="COUNTEREXAMPLE CC-008c (racy, non-strict): concurrent first use of a fresh ticket queue "
    "fails with FileNotFoundError on os.open('.alloc', O_CREAT) (lock_queue.py:104-106, macOS)",
)
def test_cc_008c_concurrent_first_use_of_a_fresh_queue_does_not_fail():
    """CC-008 (variant): the first concurrent allocators on a fresh queue must all get a ticket.
    Observed on macOS/APFS: openat(O_CREAT) of the not-yet-existing .alloc can fail with ENOENT
    for the losers of the creation race; lock_queue.py:104-106 has no retry. Not a test error:
    repro_cc_008c() reproduces it with plain threads and real pids."""
    assert repro_cc_008c() == []

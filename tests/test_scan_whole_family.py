"""Every step that looks for an attempt's processes by directory says when it could not look: the
verifier account's run root, the account itself, a path that did not resolve, a birth time. While
the fake process lives the attempt is never "cleaned" nor its card released, now or on the next
try. Fakes as in test_cleanup_keeps_run_dirs: no real process is read or signalled."""

import errno
import os
import stat
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from test_cleanup_keeps_run_dirs import (
    NAME,
    PLACES,
    _in_flight,
    _left,
    _orphan,
    _readable,
    _recover,
    _unreadable,
)
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_scan_unseen_once import failing as failing  # noqa: F401 - fixture
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import cleanup_sweep, proc_cwd, recovery, takeover, verify_cleanup
from cairnwork import verify_candidate as module
from cairnwork.confined import Sweep
from cairnwork.intake import Intake, IntakeRefused
from cairnwork.ownership import OWNER, TakeoverRefused
from cairnwork.verifier_account import AccountBusy

ERRORS = [errno.EMFILE, errno.EIO, errno.EACCES]


def _account(tmp_path):
    root = tmp_path / "acct"
    checkout = root / f"{NAME}.work" / NAME
    checkout.mkdir(parents=True)
    (checkout / "test_hidden.py").write_text("hidden")
    account = SimpleNamespace(
        run_root=root, user="", exclusive=lambda timeout=None: nullcontext(),
        require_idle=lambda: None, remove=lambda path: None,
    )  # fmt: skip
    return account, checkout


def _take(ledger, task_id, journal, runs, account, **kw):
    return takeover.supersede(
        ledger, task_id, run_root=runs, journal=journal, verifier=lambda: account, **kw
    )


@pytest.fixture
def attempt(tmp_path, monkeypatch, world):  # noqa: F811
    """An in-flight attempt whose process sits under the verifier account's run root."""
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    account, checkout = _account(tmp_path)
    world.cwd = str(checkout.resolve())
    _readable(monkeypatch, world)
    return SimpleNamespace(
        ledger=ledger,
        task_id=task_id,
        journal=journal,
        runs=runs,
        account=account,
        checkout=checkout,
    )


@pytest.mark.parametrize("code", ERRORS)
def test_the_accounts_root_unread_once(attempt, world, failing, code):  # noqa: F811
    a = attempt
    fired = failing("scandir", a.account.run_root, code)
    done = _recover(a.ledger, a.journal, a.runs, account=a.account)
    assert fired and world.alive and done.sweep_unavailable
    assert a.checkout.is_dir() and not (a.checkout / "test_hidden.py").exists()
    got = _take(a.ledger, a.task_id, a.journal, a.runs, a.account)
    assert got.status == "SUPERSEDED" and not world.alive and not a.checkout.exists()


@pytest.mark.skipif(os.geteuid() == 0, reason="root lists a closed directory")
def test_the_accounts_root_closed(attempt, world):  # noqa: F811
    a = attempt
    a.account.run_root.chmod(0o300)
    try:
        assert _recover(a.ledger, a.journal, a.runs, account=a.account).sweep_unavailable
        with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
            _take(a.ledger, a.task_id, a.journal, a.runs, a.account)
        assert world.alive
    finally:
        a.account.run_root.chmod(0o700)
    assert _take(a.ledger, a.task_id, a.journal, a.runs, a.account) and not world.alive


def test_an_account_that_cannot_be_loaded_refuses_the_takeover(attempt, monkeypatch, world):  # noqa: F811
    a = attempt
    _unreadable(monkeypatch)
    _recover(a.ledger, a.journal, a.runs, account=a.account)
    _readable(monkeypatch, world)

    def refused():
        raise IntakeRefused("BAD_ACCOUNT", "secret detail")

    with pytest.raises(TakeoverRefused, match=r"cannot be used \(IntakeRefused\)") as said:
        takeover.supersede(
            a.ledger, a.task_id, run_root=a.runs, journal=a.journal, verifier=refused
        )
    assert "secret detail" not in str(said.value) and world.alive


def test_the_marked_processes_are_swept_before_that_refusal(attempt, monkeypatch):
    a = attempt
    _unreadable(monkeypatch)
    _recover(a.ledger, a.journal, a.runs, account=a.account)
    looked = []

    def broken():
        raise IntakeRefused("BAD_ACCOUNT", "x")

    def swept(attempt_id, *_a, **_k):
        looked.append(attempt_id)
        return Sweep(listed=True)

    monkeypatch.setattr(takeover, "_swept", swept)
    with pytest.raises(TakeoverRefused, match="cannot be used"):
        takeover.supersede(a.ledger, a.task_id, run_root=a.runs, journal=a.journal, verifier=broken)
    assert looked == [ATTEMPT]


def test_a_task_without_the_mark_never_loads_the_account(attempt, world):  # noqa: F811
    a = attempt
    a.ledger.set_status(a.task_id, "FAILED")
    loaded = []
    got = takeover.supersede(
        a.ledger, a.task_id, run_root=a.runs, verifier=lambda: loaded.append(1)
    )
    assert got.status == "SUPERSEDED" and not loaded


def test_a_busy_account_reports_what_stays(attempt, monkeypatch, world):  # noqa: F811
    a = attempt
    _unreadable(monkeypatch)
    _recover(a.ledger, a.journal, a.runs, account=a.account)
    _readable(monkeypatch, world)

    def busy(timeout=None):
        raise AccountBusy("RESOURCE_LEASE_TIMEOUT")

    a.account.exclusive = busy
    left: list[str] = []
    got = _take(a.ledger, a.task_id, a.journal, a.runs, a.account, left=left)
    assert got.status == "SUPERSEDED" and not world.alive and left == [f"{NAME}.work"]


@pytest.mark.parametrize("code", ERRORS)
def test_the_cleanup_and_the_accounts_root(tmp_path, monkeypatch, world, failing, code):  # noqa: F811
    intake, _ = _orphan(tmp_path)
    account, checkout = _account(tmp_path)
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    world.cwd = str(checkout.resolve())
    _readable(monkeypatch, world)
    fired = failing("scandir", account.run_root, code)
    assert module.cleanup(intake)["kept"] == [ATTEMPT]
    assert fired and world.alive and checkout.is_dir()
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]} and not world.alive


def test_an_unclear_cleanup_leaves_no_file_of_the_verifier_account(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
):
    intake, _ = _orphan(tmp_path)
    removed = []
    account = SimpleNamespace(run_root=tmp_path / "acct", user="", remove=removed.append)
    emptied = account.run_root / f"{NAME}.work"
    (emptied / NAME).mkdir(parents=True)
    (emptied / NAME / "test_hidden.py").write_text("hidden")
    stuck = account.run_root / f"{NAME}.abc123"
    (stuck / "run").mkdir(parents=True)
    (stuck / "run" / "log").write_text("x")
    real = verify_cleanup._strip_inside  # as for a file the account made: the owner cannot
    monkeypatch.setattr(
        verify_cleanup, "_strip_inside", lambda r, top: top == stuck or real(r, top)
    )
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    _unreadable(monkeypatch)
    done = module.cleanup(intake)
    assert done["kept"] == [ATTEMPT]
    assert not [n for n in done["leftovers"][ATTEMPT] if n.startswith("files-not-removed")]
    assert (emptied / NAME).is_dir() and not list(emptied.rglob("*.py"))
    assert set(removed) == {emptied, stuck}
    assert (stuck / "run").is_dir() and not (stuck / "run" / "log").exists()


def test_the_cleanup_and_an_account_that_fails_to_load_once(tmp_path, monkeypatch, world):  # noqa: F811
    intake, _ = _orphan(tmp_path)
    account, checkout = _account(tmp_path)
    calls = []

    def load(self):
        calls.append(1)
        if len(calls) == 1:
            raise IntakeRefused("BAD_ACCOUNT", "x")
        return account

    monkeypatch.setattr(Intake, "verifier_account", load)
    world.cwd = str(checkout.resolve())
    _readable(monkeypatch, world)
    assert module.cleanup(intake)["kept"] == [ATTEMPT] and world.alive
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]} and not world.alive


@pytest.mark.parametrize("entry", ["recover", "takeover"])
def test_a_link_on_the_way_that_did_not_resolve(tmp_path, monkeypatch, world, entry):  # noqa: F811
    """Any one lstat of the link may fail: never released while the process lives."""
    (tmp_path / "real").mkdir()
    link = tmp_path / "link"
    link.symlink_to(tmp_path / "real")
    real, hits = os.lstat, []
    for nth in range(1, 13):
        base = tmp_path / "real" / str(nth)
        base.mkdir()
        world.alive = True
        ledger, task_id, journal, _, _ = _in_flight(base, world, "checkout")
        runs = link / str(nth) / "runs"
        _readable(monkeypatch, world)
        if entry == "takeover":
            _unreadable(monkeypatch)
            _recover(ledger, journal, runs)
            _readable(monkeypatch, world)
        seen = []

        def once(path, *args, seen=seen, nth=nth, **kwargs):
            if os.fspath(path) == str(link):
                seen.append(1)
                if len(seen) == nth:
                    raise OSError(errno.EIO, "x")
            return real(path, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(os, "lstat", once)
            try:
                if entry == "recover":
                    clean = not _recover(ledger, journal, runs).sweep_unavailable
                else:
                    clean = bool(
                        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
                    )
            except (TakeoverRefused, OSError):
                clean = False
        hits.append(len(seen) >= nth)
        assert not (clean and world.alive), nth
    assert hits[0]


def test_a_clone_path_that_may_not_be_resolved_counts_as_missed(tmp_path, monkeypatch):
    real = os.path.realpath

    def refuse(path, *, strict=False):
        if strict and os.fspath(path) == str(tmp_path):
            raise OSError(errno.EIO, "x")
        return real(path, strict=strict)

    monkeypatch.setattr(takeover, "attempt_dirs", lambda *a: ())  # only the clone's own path
    monkeypatch.setattr(os.path, "realpath", refuse)
    missed: list = []
    takeover._clone_scope(tmp_path, ATTEMPT, 1.0, missed)
    assert missed == [tmp_path]
    missed.clear()
    takeover._clone_scope(tmp_path / "gone", ATTEMPT, 1.0, missed)
    assert missed == []  # not there is an answer


def test_the_operators_command_looks_under_the_accounts_root(tmp_path, monkeypatch, world):  # noqa: F811
    intake, _ = _orphan(tmp_path)
    account, checkout = _account(tmp_path)
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    monkeypatch.setattr(Intake, "config", lambda self: {"agy_run_as_user": ""})
    task_id = intake.ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
    intake.journal.record(task_id, ATTEMPT, "DISPATCHED", str(intake.run_root.resolve()))
    intake.ledger.set_status(task_id, "DISPATCHED")
    world.cwd = str(checkout.resolve())
    _unreadable(monkeypatch)
    _recover(intake.ledger, intake.journal, intake.run_root, account=account)
    _readable(monkeypatch, world)
    assert intake.supersede(task_id) == {"task_id": task_id, "status": "SUPERSEDED"}
    assert not world.alive and not checkout.exists()


@pytest.mark.parametrize("entry", ["recover", "cleanup"])
def test_a_birth_time_that_cannot_be_read(tmp_path, monkeypatch, world, entry):  # noqa: F811
    for part in (recovery, cleanup_sweep):
        monkeypatch.setattr(part, "dirs_since", lambda dirs: None)  # one stat failed
    if entry == "recover":
        ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
        _readable(monkeypatch, world)
        assert _recover(ledger, journal, runs).sweep_unavailable
        assert world.alive and _left(places) == PLACES and ledger.unswept_attempt(task_id)
        return
    intake, places = _orphan(tmp_path)
    world.cwd = str(places["checkout"].resolve())
    _readable(monkeypatch, world)
    assert module.cleanup(intake)["kept"] == [ATTEMPT] and world.alive
    assert _left(places) == PLACES


def test_no_birth_time_is_no_reason_off_macos(monkeypatch):
    monkeypatch.setattr(proc_cwd, "_MACOS", False)
    assert not cleanup_sweep.undated(("/x",), None)
    monkeypatch.setattr(proc_cwd, "_MACOS", True)
    assert cleanup_sweep.undated(("/x",), None)
    assert not cleanup_sweep.undated((), None) and not cleanup_sweep.undated(("/x",), 1.0)


def test_only_an_earlier_attempt_was_missed(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    world.alive = False
    _readable(monkeypatch, world)
    ids = [ATTEMPT, "a1111111111111111", "a2222222222222222"]
    monkeypatch.setattr(takeover, "_legacy_attempts", lambda *a: [(i, "") for i in ids])
    monkeypatch.setattr(takeover.unswept, "LEGACY", ATTEMPT)
    real = takeover.attempt_dirs

    def first(roots, attempt_id, unseen=None):
        if attempt_id == ids[0] and unseen is not None:
            unseen.append(roots[0])
        return real(roots, attempt_id, unseen)

    monkeypatch.setattr(takeover, "attempt_dirs", first)
    with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)


def test_a_known_process_is_stopped_though_a_root_was_missed(tmp_path, monkeypatch, world, failing):  # noqa: F811
    intake, places = _orphan(tmp_path)
    account, _ = _account(tmp_path)
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    world.cwd = str(places["checkout"].resolve())
    _readable(monkeypatch, world)
    failing("scandir", account.run_root, errno.EIO)
    assert module.cleanup(intake)["kept"] == [ATTEMPT] and not world.alive


def test_what_was_found_before_an_error_is_kept(tmp_path, monkeypatch):
    for name in (ATTEMPT, f"{ATTEMPT}-q-v0"):
        (tmp_path / name).mkdir()

    class Torn:
        def __init__(self, it):
            self.it = it

        def __enter__(self):
            return self

        def __exit__(self, *_a):
            self.it.close()

        def __iter__(self):
            yield next(self.it)
            raise OSError(errno.EIO, "x")

    real = os.scandir
    monkeypatch.setattr(proc_cwd.os, "scandir", lambda path: Torn(real(path)))
    unseen: list = []
    assert len(proc_cwd.attempt_dirs([tmp_path], ATTEMPT, unseen)) == 1 and unseen == [tmp_path]
    assert proc_cwd.attempt_dirs(["/x\0y"], ATTEMPT, unseen) == () and len(unseen) == 2


def test_the_kept_directories_are_closed_to_others(attempt, monkeypatch):
    a = attempt
    a.checkout.chmod(0o755)
    _unreadable(monkeypatch)
    _recover(a.ledger, a.journal, a.runs, account=a.account)
    assert stat.S_IMODE(a.checkout.stat().st_mode) == 0o700

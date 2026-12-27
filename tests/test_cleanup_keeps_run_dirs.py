"""While a dead attempt's processes are not shown gone, the cleanup keeps its run directories, so
a later look still has them to tie a process to the attempt. Fake process table, readers and kill
(test_takeover_cwd.world): no real process is read or signalled."""

import os
import shutil
from contextlib import nullcontext
from types import SimpleNamespace
from typing import Any

import pytest
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

import cairnwork.confined as confined
from cairnwork import cleanup_sweep, recovery, survivor_argv, takeover, verify_cleanup
from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.journal import Journal
from cairnwork.ownership import OWNER, OwnershipLedger, TakeoverRefused

NAME = f"{ATTEMPT}-x-v0000000000000001"
PLACES = ["clone", "checkout", "private"]


@pytest.fixture(autouse=True)
def _quiet(monkeypatch):
    monkeypatch.setattr(survivor_argv, "note", lambda seen, pid: None)
    # st_birthtime is not on every platform; no directory still means no sweep by directory
    for module_ in (cleanup_sweep, recovery):
        monkeypatch.setattr(module_, "dirs_since", lambda dirs: 0.0 if dirs else None)
    # never this host's own account; Linux's run root is one the faked macOS sweep leaves alone
    monkeypatch.setattr(Intake, "verifier_account", lambda self: None)


def _make(runs):
    places = {
        "clone": runs / ATTEMPT,
        "checkout": runs / f"{NAME}.work" / NAME,
        "private": runs / f"{NAME}.abc123" / "run" / "tmp",
    }
    for path in places.values():
        path.mkdir(parents=True)
    return places


def _left(places):
    return [name for name, path in places.items() if path.exists()]


def _unreadable(monkeypatch):
    monkeypatch.setattr(confined, "_processes_with_environment", lambda: None)


def _readable(monkeypatch, world):  # noqa: F811
    monkeypatch.setattr(confined, "_processes_with_environment", world.rows)


def _in_flight(tmp_path, world, where):  # noqa: F811
    ledger = OwnershipLedger(tmp_path / "own.sqlite")
    task_id = ledger.bind("k1", {"a": 1}, OWNER, "card-k1").record.task_id
    journal = Journal(tmp_path / "journal.sqlite")
    runs = tmp_path / "runs"
    runs.mkdir()
    journal.record(task_id, ATTEMPT, "DISPATCHED", str(runs.resolve()))
    ledger.set_status(task_id, "DISPATCHED")
    places = _make(runs)
    world.cwd = str(places[where].resolve())
    return ledger, task_id, journal, runs, places


def _recover(ledger, journal, runs, notary: Any = None, account: Any = None, log=None):
    [done] = recovery.recover(
        ledger=ledger,
        notary=notary,
        journal=journal,
        run_root=runs,
        verifier_account=account,
        leftovers_log=log,
    )
    return done


@pytest.mark.parametrize("where", PLACES)
def test_the_takeover_still_has_the_directories_recovery_could_not_clear(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
    where,
):
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, where)
    _unreadable(monkeypatch)
    done = _recover(ledger, journal, runs)
    assert done.new_status == "FAILED" and done.sweep_unavailable
    assert _left(places) == PLACES and done.leftover_run_dirs == 3
    _readable(monkeypatch, world)
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert got.status == "SUPERSEDED" and not world.alive
    assert _left(places) == []


@pytest.mark.parametrize("where", ["checkout", "private"])
def test_the_takeover_sweeps_every_run_directory_of_the_attempt(tmp_path, world, where):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, where)
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    world.refuses = True
    with pytest.raises(TakeoverRefused, match="SURVIVORS_REMAIN"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)


def test_a_refused_takeover_keeps_the_directories(tmp_path, world):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    world.refuses = True
    with pytest.raises(TakeoverRefused):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert _left(places) == PLACES


def test_a_clean_recovery_removes_the_directories(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    _readable(monkeypatch, world)
    done = _recover(ledger, journal, runs)
    assert not done.sweep_unavailable and done.detail == "" and not world.alive
    assert _left(places) == [] and not ledger.unswept_attempt(task_id)


def test_a_completed_task_is_not_swept_again_so_nothing_is_kept(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    journal.record(task_id, ATTEMPT, "CANDIDATE", "0" * 40)
    notary = SimpleNamespace(verdict=lambda *_a, **_k: SimpleNamespace(verified=True))
    _unreadable(monkeypatch)
    done = _recover(ledger, journal, runs, notary)
    assert done.new_status == "COMPLETED" and done.sweep_unavailable
    assert _left(places) == []


@pytest.mark.parametrize("readable", [True, False])
def test_an_unreadable_verdict_leaves_no_file_behind(tmp_path, monkeypatch, world, readable):  # noqa: F811
    """The task stays in flight for the next recovery; its run directories hold no test by then."""
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    journal.record(task_id, ATTEMPT, "CANDIDATE", "0" * 40)
    (places["checkout"] / "test_hidden.py").write_text("secret")

    def broken(*_a, **_k):
        raise OSError("the store cannot be read")

    (_readable(monkeypatch, world) if readable else _unreadable(monkeypatch))
    cleared = []
    monkeypatch.setattr(recovery, "_remove_account_leftovers", lambda _acct, a: cleared.append(a))
    account = SimpleNamespace(
        user="x", run_root=tmp_path / "acct", exclusive=nullcontext, require_idle=lambda: None
    )
    done = _recover(ledger, journal, runs, SimpleNamespace(verdict=broken), account)
    assert done.reason.startswith("RECOVERY_ERROR")
    assert ledger.get(task_id=task_id).status == "DISPATCHED"
    assert not list(runs.rglob("test_hidden.py")) and cleared == [ATTEMPT]
    assert _left(places) == ([] if readable else PLACES)


def _orphan(tmp_path):
    (tmp_path / "verify-runs").mkdir()
    (tmp_path / "verify-runs" / ATTEMPT).write_text("")
    intake = Intake(tmp_path)
    intake.run_root.mkdir(parents=True, exist_ok=True)
    return intake, _make(intake.run_root)


@pytest.mark.parametrize("where", PLACES)
def test_a_second_cleanup_finds_what_the_first_could_not_look_for(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
    where,
):
    intake, places = _orphan(tmp_path)
    world.cwd = str(places[where].resolve())
    _unreadable(monkeypatch)
    first = module.cleanup(intake)
    assert first["kept"] == [ATTEMPT] and first["cleaned"] == []
    assert _left(places) == PLACES and ATTEMPT in first["leftovers"]
    _readable(monkeypatch, world)
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]}
    assert not world.alive and _left(places) == []


def test_a_survivor_keeps_the_attempt_on_every_cleanup(tmp_path, monkeypatch, world):  # noqa: F811
    intake, places = _orphan(tmp_path)
    world.cwd, world.refuses = str(places["checkout"].resolve()), True
    _readable(monkeypatch, world)
    for _ in range(2):
        assert module.cleanup(intake)["kept"] == [ATTEMPT]
    assert _left(places) == PLACES and (tmp_path / "verify-runs" / ATTEMPT).exists()


def test_an_unclear_cleanup_still_removes_the_verifier_accounts_directories(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
):
    intake, _ = _orphan(tmp_path)
    removed = []
    account = SimpleNamespace(run_root=tmp_path / "acct", user="", remove=removed.append)
    gone = account.run_root / f"{NAME}.work"
    gone.mkdir(parents=True)
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    _unreadable(monkeypatch)
    assert module.cleanup(intake)["kept"] == [ATTEMPT]
    assert not gone.exists() and removed


def _fill(runs, outside):
    """Files, a link out, a read-only directory, a .git, an index and a verify log."""
    places = _make(runs)
    deep = places["checkout"] / "pkg" / "tests"
    deep.mkdir(parents=True)
    (deep / "test_hidden.py").write_text("hidden\n")
    (places["checkout"] / ".git" / "objects").mkdir(parents=True)
    (places["checkout"] / ".git" / "index").write_text("names\n")
    (places["clone"] / "file").write_text("x")
    (places["clone"] / "out-file").symlink_to(outside / "keep")
    (places["clone"] / "out-dir").symlink_to(outside)
    (places["private"] / "scratch").write_text("x")
    (runs / f"{ATTEMPT}.index").write_text("x")
    log = runs / f"{NAME}.abc123" / "verifier.log"
    log.write_text("log")
    (log.parent / ".evidence").touch()
    deep.chmod(0o500)
    return places, deep, {log, log.parent / ".evidence"}


def _files(runs):
    return {p for p in runs.rglob("*") if p.is_symlink() or not p.is_dir()}


def _outside(tmp_path):
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "keep").write_text("keep")
    return tmp_path / "outside"


def _assert_emptied(runs, places, deep, kept, outside):
    assert _files(runs) == kept
    assert deep.is_dir() and places["private"].is_dir()
    assert not (places["checkout"] / ".git").exists()
    assert (outside / "keep").read_text() == "keep"


def test_an_unclear_recovery_leaves_only_directories(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    shutil.rmtree(runs)
    runs.mkdir()
    outside = _outside(tmp_path)
    places, deep, kept = _fill(runs, outside)
    world.cwd = str(deep.resolve())
    _unreadable(monkeypatch)
    done = _recover(ledger, journal, runs)
    _assert_emptied(runs, places, deep, kept, outside)
    assert "FILES_NOT_REMOVED" not in done.detail
    _readable(monkeypatch, world)
    takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert not world.alive and not deep.exists() and _files(runs) == kept


def test_an_unclear_cleanup_leaves_only_directories(tmp_path, monkeypatch, world):  # noqa: F811
    (tmp_path / "verify-runs").mkdir()
    (tmp_path / "verify-runs" / ATTEMPT).write_text("")
    intake = Intake(tmp_path)
    intake.run_root.mkdir(parents=True, exist_ok=True)
    outside = _outside(tmp_path)
    places, deep, kept = _fill(intake.run_root, outside)
    world.cwd = str(deep.resolve())
    _unreadable(monkeypatch)
    first = module.cleanup(intake)
    assert first["kept"] == [ATTEMPT]
    assert not [n for n in first["leftovers"][ATTEMPT] if n.startswith("files-not-removed")]
    _assert_emptied(intake.run_root, places, deep, kept, outside)
    _readable(monkeypatch, world)
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]}
    assert not world.alive and not deep.exists()


def _stick(monkeypatch):
    real = os.unlink

    def unlink(path, *args, **kwargs):
        if os.path.basename(path) == "stuck.py":
            raise PermissionError(1, "Operation not permitted")
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "unlink", unlink)


def test_a_file_recovery_cannot_delete_is_named(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, _, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    (places["checkout"] / "stuck.py").write_text("x")
    _stick(monkeypatch)
    _unreadable(monkeypatch)
    done = _recover(ledger, journal, runs)
    assert f"FILES_NOT_REMOVED: 1: {NAME}.work" in done.detail


def test_a_file_cleanup_cannot_delete_is_named(tmp_path, monkeypatch, world):  # noqa: F811
    intake, places = _orphan(tmp_path)
    (places["clone"] / "stuck.py").write_text("x")
    _stick(monkeypatch)
    _unreadable(monkeypatch)
    out = module.cleanup(intake)
    assert f"files-not-removed:{ATTEMPT}" in out["leftovers"][ATTEMPT]


@pytest.mark.parametrize("readable", [True, False])
def test_an_unreadable_verdict_still_names_what_stayed(tmp_path, monkeypatch, world, readable):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    journal.record(task_id, ATTEMPT, "CANDIDATE", "0" * 40)
    (places["checkout"] / "stuck.py").write_text("x")
    _stick(monkeypatch)
    world.refuses = True
    (_readable(monkeypatch, world) if readable else _unreadable(monkeypatch))

    def broken(*_a, **_k):
        raise OSError("the store cannot be read")

    log = tmp_path / "left.jsonl"
    done = _recover(ledger, journal, runs, SimpleNamespace(verdict=broken), log=log)
    assert done.reason == "RECOVERY_ERROR: OSError: the store cannot be read"
    assert done.new_status == ledger.get(task_id=task_id).status == "DISPATCHED"
    assert f"FILES_NOT_REMOVED: 1: {NAME}.work" in done.detail and done.sweep_unavailable
    assert done.leftover_run_dirs == 3 and f"{NAME}.work" in log.read_text()


def test_an_interrupted_verdict_is_still_an_interrupt(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    journal.record(task_id, ATTEMPT, "CANDIDATE", "0" * 40)
    (places["checkout"] / "test_hidden.py").write_text("x")
    _unreadable(monkeypatch)

    def stopped(*_a, **_k):
        raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _recover(ledger, journal, runs, SimpleNamespace(verdict=stopped))
    assert _files(runs) == set() and ledger.get(task_id=task_id).status == "DISPATCHED"


def test_the_takeover_names_what_it_could_not_remove(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, _, runs, places = _in_flight(tmp_path, world, "checkout")
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    (places["checkout"] / "stuck.py").write_text("x")
    intake = Intake(tmp_path)
    assert intake.run_root == runs
    monkeypatch.setattr(shutil, "rmtree", lambda *_a, **_k: None)
    monkeypatch.setattr(Intake, "ledger", ledger)
    out = intake.supersede(task_id)
    assert out["status"] == "SUPERSEDED" and f"{NAME}.work" in out["leftovers"]
    assert f"{NAME}.work" in (tmp_path / "cleanup-leftovers.jsonl").read_text()


def test_a_directory_that_vanishes_does_not_stop_the_emptying(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, _, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    (places["checkout"] / "gone").mkdir()
    deep = places["checkout"] / "pkg"
    deep.mkdir()
    for folder in (places["checkout"], deep):
        (folder / "test_hidden.py").write_text("x")
    _unreadable(monkeypatch)
    real = verify_cleanup._linked

    def linked(name, dir_fd):
        if name == "gone":
            os.rmdir(name, dir_fd=dir_fd)
        return real(name, dir_fd)

    monkeypatch.setattr(verify_cleanup, "_linked", linked)
    done = _recover(ledger, journal, runs)
    assert not (places["checkout"] / "gone").exists() and deep.is_dir()
    assert _files(runs) == set() and "FILES_NOT_REMOVED" not in done.detail


def test_a_read_only_directory_is_emptied_when_the_first_pass_ends_early(tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    deep = _make(runs)["checkout"] / "pkg"
    deep.mkdir()
    (deep / "test_hidden.py").write_text("x")
    deep.chmod(0o500)

    def early(_top):
        raise FileNotFoundError(2, "gone")

    monkeypatch.setattr(verify_cleanup, "_make_tree_writable", early)
    assert verify_cleanup.strip_run_dirs(runs, ATTEMPT) == [] and _files(runs) == set()


def test_a_link_in_place_of_a_run_directory_is_removed_not_followed(tmp_path):
    outside = _outside(tmp_path)
    runs = tmp_path / "runs"
    runs.mkdir()
    (runs / ATTEMPT).symlink_to(outside)
    (runs / f"{NAME}.work").symlink_to(outside)
    assert verify_cleanup.strip_run_dirs(runs, ATTEMPT) == []
    assert _files(runs) == set() and (outside / "keep").read_text() == "keep"

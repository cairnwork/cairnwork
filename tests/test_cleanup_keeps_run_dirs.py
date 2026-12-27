"""While a dead attempt's processes are not shown gone, the cleanup keeps its run directories, so
a later look still has them to tie a process to the attempt. Fake process table, readers and kill
(test_takeover_cwd.world): no real process is read or signalled."""

from types import SimpleNamespace

import pytest
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

import cairnwork.confined as confined
from cairnwork import cleanup_sweep, recovery, survivor_argv, takeover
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
    monkeypatch.setattr(cleanup_sweep, "dirs_since", lambda dirs: 0.0 if dirs else None)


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


def _recover(ledger, journal, runs, notary=None):
    [done] = recovery.recover(ledger=ledger, notary=notary, journal=journal, run_root=runs)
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


def test_an_unclear_cleanup_keeps_the_verifier_accounts_directories(tmp_path, monkeypatch, world):  # noqa: F811
    intake, _ = _orphan(tmp_path)
    removed = []
    account = SimpleNamespace(run_root=tmp_path / "acct", user="", remove=removed.append)
    kept = account.run_root / f"{NAME}.work"
    kept.mkdir(parents=True)
    monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
    _unreadable(monkeypatch)
    assert module.cleanup(intake)["kept"] == [ATTEMPT]
    assert kept.is_dir() and not removed
    _readable(monkeypatch, world)
    world.alive = False
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]}
    assert not kept.exists() and removed

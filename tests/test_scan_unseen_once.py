"""The look for an attempt's run directories reports by itself what it could not read: one failed
read, with nothing wrong before or after, is "not looked for" and never "none there". Same fakes
as test_cleanup_keeps_run_dirs: no real process is read or signalled."""

import errno
import os
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from test_cleanup_keeps_run_dirs import PLACES, _in_flight, _left, _orphan, _recover, _unreadable
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_cleanup_keeps_run_dirs import _readable as _readable
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import proc_cwd, takeover
from cairnwork import verify_candidate as module
from cairnwork.ownership import TakeoverRefused

ERRORS = [errno.EMFILE, errno.EIO, errno.EACCES]


@pytest.fixture
def failing(monkeypatch):
    """The next ``os.<call>`` of this very path fails once; returns the paths that did."""

    def arm(call, path, code):
        real, fired, wanted = getattr(os, call), [], os.path.realpath(path)

        def once(target=".", *args, **kwargs):
            if not fired and isinstance(target, str) and target == wanted:
                fired.append(target)
                raise OSError(code, os.strerror(code), target)
            return real(target, *args, **kwargs)

        monkeypatch.setattr(proc_cwd.os, call, once)
        return fired

    return arm


@pytest.mark.parametrize("code", ERRORS)
def test_recovery(tmp_path, monkeypatch, world, failing, code):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    _readable(monkeypatch, world)
    fired = failing("scandir", runs, code)
    done = _recover(ledger, journal, runs)
    assert fired and world.alive and done.new_status == "FAILED" and done.sweep_unavailable
    assert done.detail.startswith("SWEEP_UNAVAILABLE: the run root cannot be listed")
    assert _left(places) == PLACES  # what ties the process to the attempt is still there
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert got.status == "SUPERSEDED" and not world.alive and _left(places) == []


@pytest.mark.parametrize("code", ERRORS)
def test_the_takeover(tmp_path, monkeypatch, world, failing, code):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "private")
    _unreadable(monkeypatch)
    _recover(ledger, journal, runs)
    _readable(monkeypatch, world)
    fired = failing("scandir", runs, code)
    with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert fired and world.alive and _left(places) == PLACES
    assert takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert not world.alive


@pytest.mark.parametrize("code", ERRORS)
def test_the_dead_run_cleanup(tmp_path, monkeypatch, world, failing, code):  # noqa: F811
    intake, places = _orphan(tmp_path)
    world.cwd = str(places["checkout"].resolve())
    _readable(monkeypatch, world)
    fired = failing("scandir", intake.run_root, code)
    first = module.cleanup(intake)
    assert fired and world.alive and first["kept"] == [ATTEMPT] and _left(places) == PLACES
    assert module.cleanup(intake) == {"cleaned": [ATTEMPT]} and not world.alive


def test_one_directory_that_cannot_be_checked(tmp_path, monkeypatch, world, failing):  # noqa: F811
    ledger, _, journal, runs, places = _in_flight(tmp_path, world, "clone")
    _readable(monkeypatch, world)
    fired = failing("lstat", places["clone"], errno.EIO)
    done = _recover(ledger, journal, runs)
    assert fired and world.alive and done.sweep_unavailable and "clone" in _left(places)


def test_the_verifier_accounts_run_root(tmp_path, monkeypatch, world, failing):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    world.alive = False
    _readable(monkeypatch, world)
    account = SimpleNamespace(
        run_root=tmp_path / "acct", user="", exclusive=nullcontext, require_idle=lambda: None
    )
    account.run_root.mkdir()
    fired = failing("scandir", account.run_root, errno.EIO)
    done = _recover(ledger, journal, runs, account=account)
    assert fired and done.sweep_unavailable and ledger.unswept_attempt(task_id)


def test_every_reason_is_named(tmp_path, monkeypatch, world, failing):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    journal.record(task_id, ATTEMPT, "WORKER_STARTED", "")  # an old row: no account named
    _readable(monkeypatch, world)
    failing("scandir", runs, errno.EIO)
    detail = _recover(ledger, journal, runs).detail
    assert "the run root cannot be listed" in detail
    assert "agy_run_as_user is not set" in detail


def test_a_run_root_that_is_not_there_is_an_answer(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    world.alive = False
    _readable(monkeypatch, world)
    runs.rename(tmp_path / "moved")
    done = _recover(ledger, journal, runs)
    assert done.detail == "" and not done.sweep_unavailable
    assert ledger.unswept_attempt(task_id) is None


def test_attempt_dirs_names_the_roots_it_could_not_read(tmp_path, failing):
    (tmp_path / "file").write_text("")
    for name in ("bad", "good"):
        (tmp_path / name / ATTEMPT).mkdir(parents=True)
    roots = [tmp_path / name for name in ("missing", "file", "bad", "good")]
    failing("scandir", tmp_path / "bad", errno.EIO)
    unseen: list = []
    found = proc_cwd.attempt_dirs(roots, ATTEMPT, unseen)
    assert found == ((tmp_path / "good" / ATTEMPT).resolve(),)
    assert unseen == [tmp_path / "bad"]


@pytest.mark.parametrize("code,missed", [(errno.ENOENT, False), (errno.EIO, True)])
def test_an_entry_gone_since_the_listing_is_not_unseen(tmp_path, failing, code, missed):
    clone, other = tmp_path / ATTEMPT, tmp_path / f"{ATTEMPT}-q-v0"
    clone.mkdir()
    other.mkdir()
    failing("lstat", clone, code)
    unseen: list = []
    assert proc_cwd.attempt_dirs([tmp_path], ATTEMPT, unseen) == (other.resolve(),)
    assert unseen == ([tmp_path] if missed else [])

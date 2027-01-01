"""A run root that cannot be listed hides the attempt's run directories, so the look by working
directory misses its processes. That is "not looked for", never "gone": recovery marks the task and
the takeover refuses until the root can be listed. Same fakes as test_cleanup_keeps_run_dirs."""

import os

import pytest
from test_cleanup_keeps_run_dirs import PLACES, _in_flight, _left, _readable, _recover, _unreadable
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import takeover
from cairnwork.confined import Sweep
from cairnwork.ownership import TakeoverRefused

pytestmark = pytest.mark.skipif(os.geteuid() == 0, reason="root lists a closed directory")
CLOSED = [0o300, 0o200, 0o100, 0o000, 0o600]  # not listable, or not searchable


@pytest.fixture
def closing():
    """Close a directory now; open it again on call and at the end, so tmp_path can go."""
    shut: list = []

    def close(path, mode):
        shut.append(path)
        path.chmod(mode)
        return lambda: path.chmod(0o700)

    yield close
    for path in shut:
        path.chmod(0o700)


@pytest.mark.parametrize("mode", CLOSED)
def test_recovery_does_not_call_an_unseen_attempt_gone(tmp_path, monkeypatch, world, closing, mode):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    _readable(monkeypatch, world)
    reopen = closing(runs, mode)
    done = _recover(ledger, journal, runs)
    assert world.alive and done.new_status == "FAILED"
    assert done.sweep_unavailable and "the run root cannot be listed" in done.detail
    with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    reopen()
    assert "checkout" in _left(places)  # the directory that ties the process to the attempt
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert got.status == "SUPERSEDED" and not world.alive and _left(places) == []


@pytest.mark.parametrize("mode", CLOSED)
def test_a_root_closed_later_refuses_the_takeover(tmp_path, monkeypatch, world, closing, mode):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "private")
    _unreadable(monkeypatch)
    _recover(ledger, journal, runs)
    _readable(monkeypatch, world)
    reopen = closing(runs, mode)
    with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert world.alive and ledger.get(task_id=task_id).status == "FAILED"
    reopen()
    assert _left(places) == PLACES
    takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert not world.alive


def test_the_refused_takeover_still_sweeps(tmp_path, monkeypatch, world, closing):  # noqa: F811
    """Processes that carry the marker are found without any directory, and are still stopped."""
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    _unreadable(monkeypatch)
    _recover(ledger, journal, runs)
    closing(runs, 0o300)
    looked = []

    def swept(attempt_id, *_a, **_k):
        looked.append(attempt_id)
        return Sweep(listed=True)

    monkeypatch.setattr(takeover, "_swept", swept)
    with pytest.raises(TakeoverRefused, match="the run root cannot be listed"):
        takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert looked == [ATTEMPT]


def test_a_run_root_that_is_not_there_still_releases(tmp_path, monkeypatch, world):  # noqa: F811
    """No directory at all is an answer: the takeover looks for the clone by its path."""
    ledger, task_id, journal, runs, _ = _in_flight(tmp_path, world, "clone")
    _unreadable(monkeypatch)
    _recover(ledger, journal, runs)
    _readable(monkeypatch, world)
    runs.rename(tmp_path / "moved")
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert got.status == "SUPERSEDED" and not world.alive


def test_a_root_that_can_be_listed_is_recovered_cleanly(tmp_path, monkeypatch, world):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, "checkout")
    world.alive = False
    _readable(monkeypatch, world)
    done = _recover(ledger, journal, runs)
    assert done.detail == "" and not done.sweep_unavailable and _left(places) == []
    assert ledger.unswept_attempt(task_id) is None
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal)
    assert got.status == "SUPERSEDED"

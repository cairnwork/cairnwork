"""A tree too deep to walk (some Python versions raise RecursionError) under the state's own roots,
once the processes are shown gone: it stays and is named, and the other directories still go."""

import os
import shutil

import pytest
from test_cleanup_keeps_run_dirs import PLACES, _in_flight, _left, _orphan, _recover
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import takeover, verify_parts
from cairnwork import verify_candidate as module
from cairnwork.workspace import WorkspaceError, remove_attempt_clone

WALKERS = [(shutil, "rmtree"), (os, "fwalk")]


def _too_deep(monkeypatch, top, walkers=WALKERS):
    """``rmtree`` and ``fwalk`` fail for ``top`` and what is below it."""
    want, top = os.stat(top), os.path.realpath(top)

    def guard(real):
        def walk(path, *args, **kwargs):
            fd = kwargs.get("dir_fd")
            here = path == "." and fd is not None and os.path.samestat(os.fstat(fd), want)
            if here or (os.path.realpath(path) + "/").startswith(top + "/"):
                raise RecursionError("maximum recursion depth exceeded")
            return real(path, *args, **kwargs)

        return walk

    for owner, name in walkers:
        monkeypatch.setattr(owner, name, guard(getattr(owner, name)))


def _top(runs, places, where):
    return places[where] if where == "clone" else runs / places[where].relative_to(runs).parts[0]


@pytest.mark.parametrize("where", PLACES)
def test_a_cleanup_names_it_keeps_the_marker_and_removes_the_others(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
    where,
):
    intake, places = _orphan(tmp_path)
    _too_deep(monkeypatch, _top(intake.run_root, places, where))
    out = module.cleanup(intake)
    assert out["kept"] == [ATTEMPT] and out["cleaned"] == [] and len(out["leftovers"][ATTEMPT]) == 1
    assert _left(places) == [where]


def test_a_scratch_tree_too_deep_keeps_the_marker(tmp_path, monkeypatch, world):  # noqa: F811
    intake, places = _orphan(tmp_path)
    scratch = tmp_path / "verify-scratch" / ATTEMPT
    scratch.mkdir(parents=True)
    _too_deep(monkeypatch, scratch)
    assert module.cleanup(intake)["kept"] == [ATTEMPT]
    assert scratch.exists() and _left(places) == []


@pytest.mark.parametrize("where", PLACES)
def test_a_recovery_goes_on(tmp_path, monkeypatch, world, where):  # noqa: F811
    ledger, _, journal, runs, places = _in_flight(tmp_path, world, where)
    _too_deep(monkeypatch, _top(runs, places, where))
    done = _recover(ledger, journal, runs)
    assert done.new_status == "FAILED" and done.leftover_run_dirs == 1
    assert _left(places) == [where]


@pytest.mark.parametrize("where", PLACES)
def test_a_takeover_goes_on_and_names_it(tmp_path, monkeypatch, world, where):  # noqa: F811
    ledger, task_id, journal, runs, places = _in_flight(tmp_path, world, where)
    ledger.set_status(task_id, "FAILED", fence=(ATTEMPT, ""))
    _too_deep(monkeypatch, _top(runs, places, where))
    left: list[str] = []
    got = takeover.supersede(ledger, task_id, run_root=runs, journal=journal, left=left)
    assert got.status == "SUPERSEDED" and len(left) == 1 and _left(places) == [where]


@pytest.mark.parametrize("walker", WALKERS, ids=["rmtree", "fwalk"])
def test_an_attempt_clone_too_deep_is_a_workspace_error(tmp_path, monkeypatch, walker):
    (tmp_path / ATTEMPT / "d").mkdir(parents=True)
    _too_deep(monkeypatch, tmp_path / ATTEMPT, [walker])
    with pytest.raises(WorkspaceError, match="could not remove"):
        remove_attempt_clone(tmp_path, ATTEMPT)


def test_a_scratch_clone_too_deep_does_not_end_the_run(tmp_path, monkeypatch):
    (tmp_path / "s").mkdir()
    _too_deep(monkeypatch, tmp_path / "s")
    verify_parts.remove_tree(tmp_path / "s")
    assert (tmp_path / "s").exists()

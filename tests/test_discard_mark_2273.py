"""#2273: a discarded private directory whose removal stops after its ``run/`` is gone kept a log
(it can show hidden tests) and let the attempt's marker go. A discard now writes a mark first and
removes it last, with ``run/``; the mark keeps the marker until a clean-up takes the directory."""

from __future__ import annotations

import shutil
import types

import pytest

from cairnwork import verify_parts
from cairnwork.run_scrub import close_private
from cairnwork.run_tags import DISCARD_MARK
from cairnwork.run_tree import discard_private, discard_runs

AID = "a0123456789abcdef"
REAL = shutil.rmtree


@pytest.fixture
def stuck_at(monkeypatch):
    """``stuck_at(name)``: ``rmtree`` of any path with that name fails as a too-deep tree."""

    def install(name):
        def rmtree(path, *args, **kwargs):
            if getattr(path, "name", str(path).rsplit("/", 1)[-1]) == name:
                raise RecursionError("maximum recursion depth exceeded")
            return REAL(path, *args, **kwargs)

        rmtree.avoids_symlink_attacks = REAL.avoids_symlink_attacks  # type: ignore[attr-defined]
        monkeypatch.setattr(shutil, "rmtree", rmtree)

    return install


def _private(root, run=False):
    private = root / f"{AID}-x-v1.abcd1234"
    (private / "guard").mkdir(parents=True)
    (private / "guard" / "copy.txt").write_text("a hidden test")
    (private / "verifier.log").write_text("a hidden test")
    if run:
        (private / "run").mkdir()
    private.chmod(0o750)
    return private


def _marker(tmp_path):
    (markers := tmp_path / "verify-runs").mkdir()
    (marker := markers / AID).write_text("")
    return marker


def test_a_discard_that_stops_after_run_is_gone_keeps_the_marker(tmp_path, stuck_at):
    (root := tmp_path / "runs").mkdir()
    private = _private(root)  # run/ already gone (close_private), as #2273 found
    stuck_at("guard")
    discard_runs([types.SimpleNamespace(log_path=str(private / "verifier.log"))])
    assert sorted(p.name for p in private.iterdir()) == [DISCARD_MARK, "guard"]
    verify_parts.drop_marker(marker := _marker(tmp_path), root, None)
    assert marker.exists()


def test_the_recorder_discard_that_stops_keeps_the_marker_and_says_so(tmp_path, stuck_at, capsys):
    (root := tmp_path / "runs").mkdir()
    private = _private(root, run=True)
    stuck_at("guard")
    close_private(private, None, discard=True)
    assert not (private / "run").exists() and (private / DISCARD_MARK).exists()
    assert "could not be closed" in capsys.readouterr().err
    verify_parts.drop_marker(marker := _marker(tmp_path), root, None)
    assert marker.exists()


@pytest.mark.parametrize("run", [False, True])
def test_a_discard_that_finishes_leaves_nothing_and_lets_the_marker_go(tmp_path, run):
    (root := tmp_path / "runs").mkdir()
    discard_private(_private(root, run=run))
    assert list(root.iterdir()) == []
    verify_parts.drop_marker(marker := _marker(tmp_path), root, None)
    assert not marker.exists()


def test_a_run_too_deep_goes_last_and_the_logs_are_gone(tmp_path, stuck_at):
    (root := tmp_path / "runs").mkdir()
    private = _private(root, run=True)
    stuck_at(private.name)  # what goes last, with run/ and the mark, cannot go
    discard_private(private)
    assert sorted(p.name for p in private.iterdir()) == [DISCARD_MARK, "run"]


def test_a_mark_that_cannot_be_written_does_not_keep_the_logs(tmp_path):
    (root := tmp_path / "runs").mkdir()
    private = _private(root)
    (private / DISCARD_MARK).symlink_to(target := tmp_path / "elsewhere")
    discard_private(private)
    assert not private.exists() and not target.exists()  # the link is not followed


def test_a_linked_private_directory_is_not_followed(tmp_path):
    (root := tmp_path / "runs").mkdir()
    real = _private(tmp_path)
    (link := root / f"{AID}-x-v2.abcd1234").symlink_to(real)
    discard_private(link)
    assert link.is_symlink() and not (real / DISCARD_MARK).exists()
    assert (real / "verifier.log").exists()

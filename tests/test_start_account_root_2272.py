"""#2272: a clean-up also looks under the run root the run's account had at start (a sidecar
next to the marker), so a leftover there stays named after the account is changed or turned
off. That root is only looked at; removal stays under the account a clean-up looks up."""

from __future__ import annotations

import errno
import os

import pytest

from cairnwork import verify_candidate as module
from cairnwork.confined import Sweep
from cairnwork.intake import Intake
from cairnwork.verify_parts import START_ROOT, mark_start, start_root_left

AID = "a0123456789abcdef"


def _intake(tmp_path):
    (state := tmp_path / "state").mkdir()
    return Intake(state)


class _Account:
    def __init__(self, root):
        self.run_root = root


def _clean_looks(monkeypatch):
    monkeypatch.setattr(module, "sweep_marked", lambda *a, **k: Sweep(listed=True))


def _run_that_left(tmp_path, account_root):
    """A run with an account whose .work removal failed: the run keeps its marker (#2271)."""
    intake = _intake(tmp_path)
    work = account_root / f"{AID}-x-v1.work"
    with module._marked(intake, AID, _Account(account_root)):
        work.mkdir(parents=True)
    marker = intake.state / "verify-runs" / AID
    return intake, marker, work


def test_a_leftover_under_the_start_account_stays_named_after_the_account_is_off(
    tmp_path, monkeypatch
):
    intake, marker, work = _run_that_left(tmp_path, tmp_path / "account")
    side = marker.with_name(f"{AID}.root")
    assert marker.exists() and side.read_text() == str(tmp_path / "account")
    _clean_looks(monkeypatch)  # the intake has no account now (turned off)
    for _ in range(2):
        out = module.cleanup(intake)
        assert out["kept"] == [AID] and out["leftovers"] == {AID: [START_ROOT]}
        assert marker.exists() and work.exists()  # named, not removed under the sidecar's root
    work.rmdir()
    assert module.cleanup(intake) == {"cleaned": [AID]}
    assert not marker.exists() and not side.exists()


def test_a_run_that_leaves_nothing_takes_its_sidecar_with_its_marker(tmp_path):
    intake = _intake(tmp_path)
    (root := tmp_path / "account").mkdir()
    with module._marked(intake, AID, _Account(root)):
        assert (intake.state / "verify-runs" / f"{AID}.root").exists()
    assert list((intake.state / "verify-runs").iterdir()) == []


def test_without_an_account_no_sidecar_is_written(tmp_path):
    intake = _intake(tmp_path)
    with module._marked(intake, AID, None):
        assert [p.name for p in (intake.state / "verify-runs").iterdir()] == [AID]


def _marker(tmp_path):
    (markers := tmp_path / "verify-runs").mkdir()
    (marker := markers / AID).write_text("")
    return marker


@pytest.mark.parametrize(
    "side",
    ["dir", "link", "relative", "nul", "unreadable"],
)
def test_a_sidecar_that_cannot_be_read_or_trusted_is_named(tmp_path, side):
    marker = _marker(tmp_path)
    path = marker.with_name(f"{AID}.root")
    if side == "dir":
        path.mkdir()
    elif side == "link":
        (clean := tmp_path / "clean").mkdir()
        (target := tmp_path / "elsewhere").write_text(str(clean))
        path.symlink_to(target)  # O_NOFOLLOW: a link is not read, even to a clean root
    elif side == "relative":
        path.write_text("account")
    elif side == "nul":
        path.write_bytes(b"/\x00x")
    else:
        path.write_text(str(tmp_path))
        path.chmod(0o000)
    try:
        assert start_root_left(marker) == [START_ROOT]
    finally:
        if side == "unreadable":
            path.chmod(0o600)


def test_no_sidecar_and_a_clean_start_root_name_nothing(tmp_path):
    marker = _marker(tmp_path)
    assert start_root_left(marker) == []
    (root := tmp_path / "account").mkdir()
    (root / f"{AID}-x-v0.priv1").mkdir()  # a log kept on purpose, without run/
    marker.with_name(f"{AID}.root").write_text(str(root))
    assert start_root_left(marker) == []
    (root / f"{AID}-x-v0.priv1" / "run").mkdir()
    assert start_root_left(marker) == [START_ROOT]


def test_a_sidecar_that_cannot_be_written_keeps_the_start_mark(tmp_path, monkeypatch):
    marker = _marker(tmp_path)
    marker.with_name(f"{AID}.root").mkdir()  # in the way: open fails, suppressed
    fd = os.open(marker, os.O_RDWR)
    try:
        mark_start(fd, marker, _Account(tmp_path / "account"))
    finally:
        os.close(fd)
    assert marker.exists()


@pytest.mark.parametrize("fault", [errno.ENOSPC, errno.EDQUOT, errno.EIO, "short"])
def test_a_sidecar_whose_write_fails_is_not_left_behind(tmp_path, monkeypatch, fault):
    """As without a sidecar: once nothing of the attempt is left, a clean-up drops the marker."""
    (root := tmp_path / "account").mkdir()
    real, payload = os.write, os.fsencode(str(root))

    def write(fd, data):
        if bytes(data) != payload:
            return real(fd, data)
        if fault == "short":
            return real(fd, data[:-3])
        raise OSError(fault, os.strerror(fault))

    monkeypatch.setattr(os, "write", write)
    intake = _intake(tmp_path)
    with module._marked(intake, AID, _Account(root)):
        (clone := intake.run_root / AID).mkdir(parents=True)  # stays: the run keeps its marker
    clone.rmdir()
    marker = intake.state / "verify-runs" / AID
    assert marker.exists() and not marker.with_name(f"{AID}.root").exists()
    _clean_looks(monkeypatch)
    assert module.cleanup(intake) == {"cleaned": [AID]}

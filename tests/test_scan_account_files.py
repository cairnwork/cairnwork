"""A file nobody could delete under the verifier account's run root is named as such: a kept,
emptied directory must not look the same. Fakes as in test_scan_whole_family."""

import errno
import os
import shutil
import stat
from types import SimpleNamespace

import pytest
from test_cleanup_keeps_run_dirs import NAME, _in_flight, _orphan, _recover, _unreadable
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_scan_whole_family import _account
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import verify_candidate as module
from cairnwork import verify_cleanup
from cairnwork.intake import Intake
from cairnwork.verifier_account import VerifierAccountError


@pytest.mark.parametrize("entry", ["recover", "cleanup"])
def test_a_file_that_would_not_go_is_not_shown_as_an_emptied_directory(
    tmp_path,
    monkeypatch,
    world,  # noqa: F811
    entry,
):
    account, checkout = _account(tmp_path)
    real, stuck = os.unlink, "test_hidden.py"

    def refuse(path):
        raise VerifierAccountError("cannot remove")

    def unlink(path, *args, **kwargs):
        if os.path.basename(os.fspath(path)) == stuck:
            raise PermissionError(errno.EPERM, "x")
        return real(path, *args, **kwargs)

    account.remove = refuse
    _unreadable(monkeypatch)
    names = [f"{NAME}.work"]
    for path in (checkout, account.run_root / f"{NAME}.priv"):  # the second one can be emptied
        path.mkdir(exist_ok=True)
    if entry == "recover":
        ledger, _, journal, runs, _ = _in_flight(tmp_path, world, "clone")
        monkeypatch.setattr(os, "unlink", unlink)
        notes = _recover(ledger, journal, runs, account=account).detail.split("; ")
        said = [n for n in notes if n.startswith("FILES_NOT_REMOVED")]
        assert len(said) == 1 and names[0] in said[0] and ".priv" not in said[0]
    else:
        intake, _ = _orphan(tmp_path)
        monkeypatch.setattr(Intake, "verifier_account", lambda self: account)
        monkeypatch.setattr(os, "unlink", unlink)
        left = module.cleanup(intake)["leftovers"][ATTEMPT]
        held = [n for n in left if n.startswith("files-not-removed:")]
        assert held == [f"files-not-removed:{names[0]}"] and f"{NAME}.priv" in left
    assert (checkout / stuck).exists()


BB = NAME.rpartition("-v")[0] + "-vbb"
SHAPES = {  # the owner's directories from the run root down, with the modes a run gives them
    "checkout": {f"{NAME}.work": 0o3770},
    "blackbox-checkout": {f"{BB}.work": 0o3770},
    "private": {f"{NAME}.abc": 0o750, f"{NAME}.abc/run": 0o3770, f"{NAME}.abc/run/tmp": 0o2770},
}
SHAPES["private-with-log"] = SHAPES["private"]


@pytest.mark.parametrize("shape", SHAPES)
def test_the_account_deletes_its_own_files_before_the_owner_shuts_the_directories(
    tmp_path, monkeypatch, shape
):
    """The owner can neither delete what the account made nor may shut it in: the account cannot
    pass a 0700 directory. Its files must be gone, at once and after the next clean cleanup."""
    root = tmp_path / "acct"
    parents = [root / name for name in SHAPES[shape]]
    theirs = parents[-1] / "theirs"
    theirs.mkdir(parents=True)
    (theirs / "test_hidden.py").write_text("hidden")
    for path, mode in zip(parents, SHAPES[shape].values(), strict=True):
        path.chmod(mode)
    if shape == "private-with-log":
        (parents[0] / verify_cleanup.EVIDENCE_MARK).touch()
        (parents[0] / "verifier.log").write_text("log")
    real, by_account = os.unlink, []

    def unlink(path, *args, **kwargs):
        if os.path.basename(os.fspath(path)) == "test_hidden.py" and not by_account:
            raise PermissionError(errno.EPERM, "x")
        return real(path, *args, **kwargs)

    def remove(path):
        if theirs.exists() and all(stat.S_IMODE(p.stat().st_mode) & 0o010 for p in parents):
            by_account.append(path)
            shutil.rmtree(theirs)
            by_account.clear()

    monkeypatch.setattr(os, "unlink", unlink)
    account = SimpleNamespace(run_root=root, user="", remove=remove)
    held = verify_cleanup._remove_account_leftovers(account, ATTEMPT, False)  # type: ignore[arg-type]
    assert held == [] and not theirs.exists() and parents[-1].is_dir()
    verify_cleanup._remove_account_leftovers(account, ATTEMPT)  # type: ignore[arg-type]
    if shape == "private-with-log":
        assert (parents[0] / "verifier.log").exists() and not parents[1].exists()
    else:
        assert not parents[0].exists()

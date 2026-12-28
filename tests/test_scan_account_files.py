"""A file nobody could delete under the verifier account's run root is named as such: a kept,
emptied directory must not look the same. Fakes as in test_scan_whole_family."""

import errno
import os

import pytest
from test_cleanup_keeps_run_dirs import NAME, _in_flight, _orphan, _recover, _unreadable
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_scan_whole_family import _account
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import verify_candidate as module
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

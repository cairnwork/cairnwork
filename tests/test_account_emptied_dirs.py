"""With the real verifier account: a recovery that cannot see the process table leaves no hidden
test under the account's run root, and does not stop the next clean-up or the next account run."""

import pytest
from run_root_scope import own_run_names
from test_recovery_leftovers import (
    _assert_clean_and_logs_kept,
    _hidden,
    _kill_in_p2p,
    _recover,
)
from test_recovery_leftovers import p2p_project as p2p_project  # noqa: F401 - fixture

from cairnwork import confined
from cairnwork.run_scrub import stale_run_error
from cairnwork.verifier_account import VerifierAccount
from cairnwork.verify_cleanup import _holds_files, _remove_account_leftovers


@pytest.mark.sandbox
@pytest.mark.verifier_account
@pytest.mark.parametrize("step", ["q", "r"])
def test_an_unclear_recovery_leaves_no_file_of_the_account(
    p2p_project,  # noqa: F811
    tmp_path,
    monkeypatch,
    step,
):
    account = VerifierAccount()
    root = account.run_root
    with own_run_names(root, account) as own:
        _kill_in_p2p(p2p_project, tmp_path, step, root, "account")
        with monkeypatch.context() as patch:
            patch.setattr(confined, "_processes_with_environment", lambda: None)
            (done,) = _recover(tmp_path, account)
        attempt = done.attempt_id
        own.append(f"{attempt}-")
        assert done.new_status == "FAILED" and done.sweep_unavailable
        assert "FILES_NOT_REMOVED" not in done.detail
        kept = _hidden(root, attempt)
        assert kept and not [path for path in kept if _holds_files(path)]
        with account.exclusive():
            account.require_idle()
            _remove_account_leftovers(account, attempt)
            assert not (stale_run_error(account, p2p_project[0]) or "").count(attempt)
        _assert_clean_and_logs_kept(root, attempt)

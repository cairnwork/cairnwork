"""A file nobody could delete under the verifier account's run root is named as such: a kept,
emptied directory must not look the same. Fakes as in test_scan_whole_family."""

import errno
import os
import shutil
import stat
from contextlib import nullcontext

import pytest
from test_cleanup_keeps_run_dirs import NAME, _in_flight, _orphan, _recover, _unreadable
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_scan_whole_family import _account
from test_takeover_cwd import ATTEMPT, world  # noqa: F401 - fixture

from cairnwork import takeover, verify_cleanup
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


BB = NAME.rpartition("-v")[0] + "-vbb"
SHAPES = {  # the owner's directories from the run root down, with the modes a run gives them
    "checkout": {f"{NAME}.work": 0o3770},
    "blackbox-checkout": {f"{BB}.work": 0o3770},
    "private": {f"{NAME}.abc": 0o750, f"{NAME}.abc/run": 0o3770, f"{NAME}.abc/run/tmp": 0o2770},
}
SHAPES["private-with-log"] = SHAPES["private"]


class _Account:
    """The account by its rights: only ``remove`` can delete ``theirs``, and only while every
    directory above it lets the group in. ``fail`` is what the first calls of it do."""

    user = ""

    def __init__(self, monkeypatch, root, parents, fail=()):
        self.run_root, self.parents, self.fail = root, parents, list(fail)
        self.theirs = parents[-1] / "theirs"
        self._may = False
        owner = verify_cleanup._owner

        def guard(real):
            def guarded(path, *args, **kwargs):
                name = os.path.basename(os.fspath(path))
                if name.startswith(("test_hidden", "deep")) and not self._may:
                    raise PermissionError(errno.EPERM, "x")
                return real(path, *args, **kwargs)

            return guarded

        monkeypatch.setattr(os, "unlink", guard(os.unlink))
        monkeypatch.setattr(os, "rmdir", guard(os.rmdir))
        monkeypatch.setattr(
            verify_cleanup, "_owner", lambda p: -1 if self.theirs in (p, *p.parents) else owner(p)
        )

    def remove(self, path):
        how = self.fail.pop(0) if self.fail else ""
        if how == "raises":
            raise VerifierAccountError("timed out")
        if how == "nothing" or not self.theirs.exists():
            return
        if all(stat.S_IMODE(p.stat().st_mode) & 0o010 for p in self.parents):
            self._may = True
            shutil.rmtree(self.theirs)
            self._may = False


def _made(root, shape, monkeypatch, fail=()):
    parents = [root / name for name in SHAPES[shape]]
    account = _Account(monkeypatch, root, parents, fail)
    account.theirs.mkdir(parents=True)
    (account.theirs / "test_hidden.py").write_text("hidden")
    for path, mode in zip(parents, SHAPES[shape].values(), strict=True):
        path.chmod(mode)
    if shape == "private-with-log":
        (parents[0] / verify_cleanup.EVIDENCE_MARK).touch()
        (parents[0] / "verifier.log").write_text("log")
    return account


def _clean(account, gone):
    return verify_cleanup._remove_account_leftovers(account, ATTEMPT, gone)


def _assert_nothing_left(account, shape):
    if shape == "private-with-log":
        assert (account.parents[0] / "verifier.log").exists() and not account.parents[1].exists()
    else:
        assert not account.parents[0].exists()


@pytest.mark.parametrize("shape", SHAPES)
def test_the_account_deletes_its_own_files_before_the_owner_shuts_the_directories(
    tmp_path, monkeypatch, shape
):
    """The owner can neither delete what the account made nor may shut it in: the account cannot
    pass a 0700 directory. Its files must be gone, at once and after the next clean cleanup."""
    account = _made(tmp_path / "acct", shape, monkeypatch)
    assert _clean(account, False) == [] and not account.theirs.exists()
    assert stat.S_IMODE(account.parents[-1].stat().st_mode) == 0o700
    _clean(account, True)
    _assert_nothing_left(account, shape)


@pytest.mark.parametrize("again", [False, True], ids=["unclear-again", "gone"])
@pytest.mark.parametrize("how", ["raises", "nothing"])
@pytest.mark.parametrize("shape", SHAPES)
def test_one_failed_delete_by_the_account_does_not_shut_its_files_in(
    tmp_path, monkeypatch, shape, how, again
):
    account = _made(tmp_path / "acct", shape, monkeypatch, [how])
    assert len(_clean(account, False)) == 1 and account.theirs.exists()  # named, and not shut in
    assert _clean(account, again) == [] and not account.theirs.exists()
    _clean(account, True)
    _assert_nothing_left(account, shape)


@pytest.mark.parametrize("theirs", ["empty-directory", "file"])
@pytest.mark.parametrize("shape", SHAPES)
def test_an_unclear_cleanup_keeps_every_directory_a_process_may_be_in(
    tmp_path, monkeypatch, shape, theirs
):
    """Also when the account's delete failed and the owner could remove all of it: the takeover
    ties a hidden process to the attempt by these directories."""
    account = _made(tmp_path / "acct", shape, monkeypatch, ["raises"])
    account._may = True
    shutil.rmtree(account.theirs)
    account._may = False
    if theirs == "file":
        account.theirs.write_text("x")
    else:
        account.theirs.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("x")
    (account.parents[-1] / "link").symlink_to(outside)
    modes = {p: p.stat().st_mode for p in account.parents}
    assert _clean(account, False) == []
    assert {p: p.stat().st_mode for p in account.parents} == modes  # there, and open
    assert not account.theirs.is_file() and (outside / "kept").exists()
    assert not (account.parents[-1] / "link").is_symlink()
    _clean(account, True)
    _assert_nothing_left(account, shape)


def test_the_modes_that_come_back_are_the_ones_that_were_there(tmp_path, monkeypatch):
    """And a link put in the place of a directory meanwhile is not followed."""
    top, outside = tmp_path / "top", tmp_path / "outside"
    for path, mode in ((top, 0o2750), (top / "a", 0o711), (top / "b", 0o755), (outside, 0o755)):
        path.mkdir()
        path.chmod(mode)

    def shut(*_):
        (top / "a").chmod(0o700)
        (top / "b").rmdir()
        (top / "b").symlink_to(outside)
        outside.chmod(0o700)
        return False

    monkeypatch.setattr(verify_cleanup, "_emptied", shut)
    assert not verify_cleanup._shut(tmp_path, top)
    found = [stat.S_IMODE(p.stat().st_mode) for p in (top, top / "a", outside)]
    assert found == [0o2750, 0o711, 0o700]


@pytest.mark.parametrize("look, answer", [("_holds_files", True), ("_exists", False)])
def test_a_look_that_fails_counts_as_the_unsafe_answer(tmp_path, monkeypatch, look, answer):
    def fail(path):
        raise PermissionError(errno.EACCES, "x")

    monkeypatch.setattr(verify_cleanup, look, fail)
    ask = verify_cleanup._may_hold if answer else verify_cleanup._all_ours
    assert ask(tmp_path) is answer


def test_a_file_of_the_account_is_seen_among_the_owners(tmp_path, monkeypatch):
    (tmp_path / "f").touch()
    monkeypatch.setattr(verify_cleanup, "_owner", lambda p: -1 if p.name == "f" else os.getuid())
    assert not verify_cleanup._all_ours(tmp_path)


def test_the_directories_are_not_even_shut_for_a_moment_over_the_accounts_files(
    tmp_path, monkeypatch
):
    """A crash at that moment would leave them shut."""
    account = _made(tmp_path / "acct", "private", monkeypatch, ["raises"])
    monkeypatch.setattr(verify_cleanup, "_emptied", lambda *_: pytest.fail("shut"))
    assert len(_clean(account, False)) == 1


@pytest.mark.parametrize("late", ["file", "directory"])
@pytest.mark.parametrize("shape", SHAPES)
def test_what_the_account_makes_while_the_directories_are_shut_is_not_shut_in(
    tmp_path, monkeypatch, shape, late
):
    """A process that was not seen may still write after the look and before the directories are
    shut."""
    account = _made(tmp_path / "acct", shape, monkeypatch)
    real, wrote = verify_cleanup._emptied, []

    def emptied(root, top):
        if not wrote:
            wrote.append(top)
            (account.theirs / "deep").mkdir(parents=True)
            if late == "file":
                (account.theirs / "test_hidden_late.py").write_text("hidden")
        return real(root, top)

    monkeypatch.setattr(verify_cleanup, "_emptied", emptied)
    _clean(account, False)
    monkeypatch.setattr(verify_cleanup, "_emptied", real)
    _clean(account, True)
    assert wrote and not account.theirs.exists()
    _assert_nothing_left(account, shape)


def test_a_directory_that_cannot_be_listed_is_not_known_to_be_the_owners(tmp_path, monkeypatch):
    (tmp_path / "sub").mkdir()
    assert verify_cleanup._all_ours(tmp_path) and verify_cleanup._all_ours(tmp_path / "gone")
    real = os.scandir

    def scandir(path):
        if os.fspath(path).endswith("sub"):
            raise PermissionError(errno.EACCES, "x")
        return real(path)

    monkeypatch.setattr(os, "scandir", scandir)
    assert not verify_cleanup._all_ours(tmp_path)


def test_a_failed_delete_does_not_keep_the_owners_own_files(tmp_path, monkeypatch):
    account = _made(tmp_path / "acct", "checkout", monkeypatch, ["raises"])
    account._may = True
    shutil.rmtree(account.theirs)
    (account.parents[0] / "ours").mkdir()
    (account.parents[0] / "ours" / "test_ours.py").write_text("hidden")
    assert _clean(account, False) == []
    assert (account.parents[0] / "ours").is_dir()
    assert not (account.parents[0] / "ours" / "test_ours.py").exists()
    assert stat.S_IMODE(account.parents[0].stat().st_mode) == 0o700


def test_the_takeover_waits_shortly_for_the_account_and_logs_what_stays(tmp_path, monkeypatch):
    account = _made(tmp_path / "acct", "checkout", monkeypatch, ["raises"])
    waited = []

    def exclusive(wait):
        waited.append(wait)
        return nullcontext()

    account.exclusive = exclusive  # type: ignore[attr-defined]
    left, log = [], tmp_path / "leftovers.log"
    takeover._clear_account(account, [ATTEMPT], left, log, "task-1")
    assert waited == [takeover.ACCOUNT_WAIT] and takeover.ACCOUNT_WAIT <= 30
    assert left == [f"{NAME}.work"]
    assert "task-1" in log.read_text() and f"{NAME}.work" in log.read_text()

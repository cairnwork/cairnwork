"""The account's processes end even where kill refuses ``-9 -1`` (procps on Ubuntu 26.04)."""

import subprocess
import time
from types import SimpleNamespace

import pytest

from cairnwork import verifier_account, verifier_escape
from cairnwork.verifier_account import VerifierAccount
from cairnwork_sandbox import bwrap

ACCOUNT = VerifierAccount()


def kill_all(monkeypatch, platform, accepted):
    """(processes left, the kill commands) with one process that only the ``accepted`` form ends."""
    table, kills = [(100, 1)], []

    def run(argv, **kwargs):
        form = argv[argv.index("/bin/kill") :]
        kills.append(argv)
        if form in accepted:
            table.clear()
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    monkeypatch.setattr(verifier_account.sys, "platform", platform)
    monkeypatch.setattr(verifier_account, "_backend", lambda: bwrap.BACKEND)
    monkeypatch.setattr(bwrap, "_binary", lambda: "/usr/bin/bwrap")
    monkeypatch.setattr(verifier_escape, "kill_target_ok", lambda user: True)
    monkeypatch.setattr(VerifierAccount, "_list", lambda self, deadline, attempts: list(table))
    monkeypatch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})  # none exempt
    monkeypatch.setattr(verifier_account.subprocess, "run", run)  # no signal is sent
    return VerifierAccount(user="x").kill_all(), kills


PLAIN, DASHES = ["/bin/kill", "-9", "-1"], ["/bin/kill", "-9", "--", "-1"]


def test_a_kill_that_refuses_the_plain_form_gets_the_other_one(monkeypatch):
    left, kills = kill_all(monkeypatch, "linux", [DASHES])
    assert left == 0 and len(kills) == 2
    # the sudoers rule allows exactly these two: kill -9 -1, and the sandbox binary
    assert kills[0][-4:] == ["--", *PLAIN]
    assert kills[1][kills[1].index("--") + 1] == "/usr/bin/bwrap"


@pytest.mark.parametrize("platform", ["linux", "darwin"])
def test_the_plain_form_is_first_and_enough_where_it_works(monkeypatch, platform):
    left, kills = kill_all(monkeypatch, platform, [PLAIN])
    assert left == 0 and [k[-3:] for k in kills] == [PLAIN]


def test_a_process_no_form_ends_is_reported(monkeypatch):
    left, kills = kill_all(monkeypatch, "linux", [])
    assert left == 1 and len(kills) == 5


def test_macos_keeps_to_the_plain_form(monkeypatch):
    left, kills = kill_all(monkeypatch, "darwin", [])
    assert left == 1 and all(k[-3:] == PLAIN for k in kills)


@pytest.mark.sandbox
@pytest.mark.verifier_account
def test_kill_all_really_ends_the_accounts_processes():
    with ACCOUNT.exclusive(60):
        sleeper = subprocess.Popen(ACCOUNT.wrap(["/bin/sleep", "60"], None), start_new_session=True)
        deadline = time.monotonic() + 30
        while ACCOUNT.count() < 1:  # kill_all before it has started would end nothing
            assert sleeper.poll() is None and time.monotonic() < deadline
            time.sleep(0.1)
        assert ACCOUNT.kill_all() == 0
        assert sleeper.wait(timeout=30) != 0

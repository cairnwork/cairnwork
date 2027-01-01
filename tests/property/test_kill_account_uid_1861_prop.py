"""#1861 (Refs #1849) as a property: ``sudo -u <user> kill -9 -1`` ends every process of a uid,
so it is run only for a known account that is neither root nor the caller. For any other target
nothing is run and no caller reads the answer as clean. Fake password table, uid and
subprocess: no real process is listed or signalled."""

from __future__ import annotations

import os
import pwd
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork.verifier_account import VerifierAccount, VerifierAccountError

UIDS = st.integers(1, 70_000)
# whose uid the account name resolves to; "unknown": there is no such account
TARGETS = st.sampled_from(["root", "caller", "other", "unknown"])
OWNERS = st.one_of(st.just(0), UIDS)


def _idle(account):
    try:
        account.require_idle()
    except VerifierAccountError:
        return "refused"
    return "idle"


@given(TARGETS, OWNERS, UIDS)
@example("root", 501, 600)
@example("caller", 501, 600)  # the bug: kill -9 -1 as the owner ends the desktop
@example("unknown", 501, 600)
@example("other", 501, 600)  # a real verifier account is still cleared
def test_kill_all_of_a_uid_only_for_a_separate_account(target, owner, other):
    if other == owner:
        other += 1
    table = {"root": 0, "caller": owner, "other": other}
    ran: list[list[str]] = []

    def getpwnam(name):
        return SimpleNamespace(pw_uid=table[name])

    def run(argv, **_kwargs):
        ran.append([str(part) for part in argv])
        return subprocess.CompletedProcess(argv, 0, "", "")

    ok = target == "other"
    with (
        mock.patch.object(pwd, "getpwnam", getpwnam),
        mock.patch.object(os, "getuid", lambda: owner),
        mock.patch.object(subprocess, "run", run),
        mock.patch.object(VerifierAccount, "_list", lambda self, deadline, attempts: []),
        mock.patch.object(VerifierAccount, "_real_paths", lambda self, pids: {}),
    ):
        account = VerifierAccount(user=target, root=Path("/nonexistent"))
        left = account.kill_all()
        idle = _idle(account)
        escaped = int(account.reap())
        usable = None if ok else account.available()

    kills = [argv for argv in ran if "/bin/kill" in argv]
    drawn = f"target={target} owner={owner} other={other}"
    if ok:
        assert (left, idle, escaped) == (0, "idle", 0), f"{drawn}: {left} {idle} {escaped}"
        # kill_all, require_idle and reap each run every kill form: two on Linux (#2245), else one
        forms = 2 if sys.platform.startswith("linux") else 1
        assert len(kills) == 3 * forms and all(a[1:4] == ["-n", "-u", target] for a in kills), kills
    else:
        assert not kills, f"{drawn}: ran {kills}"
        assert (left, idle, usable) == (-1, "refused", False), f"{drawn}: {left} {idle} {usable}"
        assert escaped >= 1, f"{drawn}: reap said {escaped}"

"""#2242 as a property: the account's processes end whichever spelling of "kill everything" the
host's kill accepts. Over generated process tables, the forms a Linux kill accepts, how many
accepted kills it takes (a process forking under the signal) and the attempts allowed: with each
form tried often enough, nothing is left; with neither accepted, every process is still reported;
and every command is one the sudoers rule allows. macOS keeps to the plain form. Fake process
table and kill: no real process is listed or signalled."""

from __future__ import annotations

from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import verifier_account, verifier_escape
from cairnwork.verifier_account import VerifierAccount
from cairnwork_sandbox import bwrap

PLAIN, DASHES = ("/bin/kill", "-9", "-1"), ("/bin/kill", "-9", "--", "-1")
PIDS = st.lists(st.integers(100, 30000), min_size=1, max_size=8, unique=True)
FORMS = st.sampled_from([{DASHES}, {PLAIN}, {PLAIN, DASHES}, set()])  # what this kill accepts


@given(
    PIDS,
    FORMS,
    st.integers(1, 3),
    st.integers(0, 4),
    st.sampled_from(["linux", "linux2", "darwin"]),
)
def test_the_processes_end_whichever_form_the_kill_accepts(pids, accepted, needed, spare, platform):
    if platform == "darwin":
        accepted = accepted & {PLAIN}  # the other spelling is for Linux only
    # each of the two forms gets at least ``needed`` tries
    attempts = 2 * needed + spare
    table = [(pid, 1) for pid in pids]
    kills: list[list[str]] = []
    taken = 0

    def run(argv, **kwargs):
        nonlocal taken
        kills.append(argv)
        if tuple(argv[argv.index("/bin/kill") :]) in accepted:
            taken += 1
            if taken >= needed:
                table.clear()
        return SimpleNamespace(returncode=1, stdout="", stderr="")

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(verifier_account.sys, "platform", platform)
        patch.setattr(verifier_account, "_backend", lambda: bwrap.BACKEND)
        patch.setattr(bwrap, "_binary", lambda: "/usr/bin/bwrap")
        patch.setattr(verifier_escape, "kill_target_ok", lambda user: True)
        patch.setattr(VerifierAccount, "_list", lambda self, deadline, tries: list(table))
        patch.setattr(VerifierAccount, "_real_paths", lambda self, seen: {})  # none exempt
        patch.setattr(verifier_account.subprocess, "run", run)  # no signal is sent
        left = VerifierAccount(user="x").kill_all(attempts)

    drawn = f"platform={platform} accepted={sorted(accepted)} needed={needed} attempts={attempts}"
    assert left == (0 if accepted else len(pids)), f"{drawn}: {left} processes left"
    assert len(kills) <= attempts, drawn
    for number, argv in enumerate(kills):
        assert argv[:5] == [verifier_account.SUDO, "-n", "-u", "x", "--"], drawn
        # sudoers allows exactly these two: kill -9 -1, and the sandbox binary
        assert tuple(argv[5:]) == PLAIN or argv[5] == "/usr/bin/bwrap", f"{drawn}: {argv}"
        if number == 0 or platform == "darwin":
            assert tuple(argv[5:]) == PLAIN, f"{drawn}: {argv}"

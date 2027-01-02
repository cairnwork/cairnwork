"""#2232: a collect run stopped early as another account does not count its own sandbox; a process
of the account outside the sandbox is still counted."""

import subprocess
import time
from types import SimpleNamespace

import pytest
from conftest import commit_change
from run_root_scope import own_run_id, own_run_names

from cairnwork import proc_ns, verifier_account, verifier_escape, verifier_group, verifier_seen
from cairnwork.collect_reader import read_collected
from cairnwork.collect_stop import CollectStop
from cairnwork.verifier_account import VerifierAccount
from cairnwork.verifier_spec import VerifierSpec
from cairnwork.verifiers import run_verifiers
from cairnwork.verify_context import VerifyContext
from cairnwork_sandbox import bwrap

ACCOUNT = VerifierAccount()
_OWN: list[str] = []


def status(proc, pid, ppid, nspid):
    (proc / str(pid)).mkdir()
    (proc / str(pid) / "status").write_text(f"PPid:\t{ppid}\nNSpid:\t{nspid}\n")


def test_the_members_are_the_inits_and_what_is_below_them(tmp_path):
    status(tmp_path, 100, 1, "100")  # sudo, the leader
    status(tmp_path, 101, 100, "101")  # the bwrap monitor
    status(tmp_path, 102, 101, "102\t1")  # its namespace init
    status(tmp_path, 103, 102, "103\t2")
    status(tmp_path, 104, 103, "104\t3")
    status(tmp_path, 105, 101, "105")  # below the monitor, outside the namespace
    status(tmp_path, 200, 1, "200\t1")  # another sandbox
    status(tmp_path, 106, 104, "106\t5\t1")  # a namespace inside the sandbox
    assert proc_ns.sandbox_members(100, str(tmp_path)) == {102, 103, 104, 106}
    status(tmp_path, 107, 101, "107\t1")  # a second init beside the first: which is the run's?
    assert proc_ns.sandbox_members(100, str(tmp_path)) == set()


class Account:
    user = "nobody"

    def _real_paths(self, pids):
        return {}


def test_the_count_leaves_out_only_the_runs_own_sandbox(monkeypatch):
    rows = [(101, 100, 100, "S"), (102, 101, 102, "S"), (103, 102, 102, "R")]
    escaped = (900, 1, 900, "S")
    monkeypatch.setattr(proc_ns, "sandbox_members", lambda group: {102, 103})
    for listed, count in ((rows, 1), ([*rows, escaped], 2)):  # 1: the collector (``main``)
        monkeypatch.setattr(verifier_group, "_rows", lambda u, t, got=listed: got)
        deadline = time.monotonic() + 30
        assert verifier_group.count_escaped(Account(), 100, 1, deadline) == (count, 1)
        assert verifier_group.settle(Account(), 100, 1, deadline) == count - 1


@pytest.mark.parametrize("alive", [False, True])
def test_a_sandbox_member_that_outlives_the_kill_is_not_clean(monkeypatch, alive):
    # reap() lists the whole account again after its kill, with nothing left out
    before = [(101, 100, 100, "S"), (102, 101, 102, "S")]
    after = [(102, 1)] if alive else []
    monkeypatch.setattr(proc_ns, "sandbox_members", lambda group: {102})
    monkeypatch.setattr(verifier_group, "_rows", lambda user, timeout: before)
    monkeypatch.setattr(verifier_escape, "kill_target_ok", lambda user: True)
    monkeypatch.setattr(VerifierAccount, "_list", lambda self, deadline, attempts: after)
    monkeypatch.setattr(VerifierAccount, "_real_paths", lambda self, pids: {})  # none exempt
    monkeypatch.setattr(verifier_seen, "before_kill", lambda user, count, deadline: ({}, deadline))
    ran = SimpleNamespace(returncode=0)  # the kill ran
    done = SimpleNamespace(run=lambda *a, **k: ran, SubprocessError=subprocess.SubprocessError,
                           TimeoutExpired=subprocess.TimeoutExpired)  # fmt: skip
    monkeypatch.setattr(verifier_account, "subprocess", done)  # no real kill
    assert (int(ACCOUNT.reap(1, group=100)) > 0) is alive


def test_an_account_run_policy_has_its_own_pid_namespace(tmp_path):
    # what the count leaves out rests on this: every run that reap() counts is under this policy
    policy = bwrap.build_policy((), (tmp_path / "w",), mask_home_credentials=False)
    assert "--unshare-all" in policy.text.splitlines()


@pytest.fixture
def _clean_run_root():
    with own_run_names(ACCOUNT.run_root, ACCOUNT, _OWN):
        yield


def slow_commit(repo):
    slow = "import time\n\ndef test_ok():\n    time.sleep(20)\n"  # still running when stopped
    return commit_change(repo, {"tests/test_ok.py": slow})


def collect(repo, head):
    spec = VerifierSpec("c", ("tests/test_ok.py",), collect_only=True, announce=False)
    ctx = VerifyContext(repo, ACCOUNT.run_root, account=ACCOUNT)
    return run_verifiers(ctx, head, (spec,), own_run_id(_OWN))[0]


@pytest.mark.sandbox
@pytest.mark.verifier_account
def test_a_stopped_collect_run_is_readable_every_time(repo, _clean_run_root):
    head = slow_commit(repo)
    for _ in range(3):
        run = collect(repo, head)
        assert run.survivors == 0, getattr(run.survivors, "reasons", ())
        assert not read_collected(run).unusable


@pytest.mark.sandbox
@pytest.mark.verifier_account
def test_a_process_outside_the_sandbox_is_still_counted(repo, monkeypatch, _clean_run_root):
    outsiders: list[subprocess.Popen] = []
    stop = CollectStop.__call__

    def with_outsider(self):
        done = stop(self)
        if done and not outsiders:
            argv = ACCOUNT.wrap(["/bin/sleep", "60"], None)
            outsiders.append(subprocess.Popen(argv, start_new_session=True))
            time.sleep(1)
        return done

    monkeypatch.setattr(CollectStop, "__call__", with_outsider)
    try:
        run = collect(repo, slow_commit(repo))
    finally:
        for process in outsiders:
            process.wait(timeout=30)  # the account's kill ended it
    assert outsiders and run.survivors >= 1
    assert read_collected(run).unusable.startswith("collect-survivors")

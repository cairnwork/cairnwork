"""Records, listings and checks (8c121ce817, df910f4328, df47c0bbb2, 5492d92b6e, bcd5c90b7d,
0e5efff354, a52183c693, 2b4d597911, 739b4f5408)."""

import inspect
import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

FAST = settings(max_examples=20, deadline=None)
NAME = st.from_regex(r"[a-z]{3,8}", fullmatch=True)


@FAST
@given(detail=NAME)
def test_a_hidden_no_teeth_refusal_adds_the_fixed_hint_and_never_the_detail(detail):
    from cairnwork.deferred_overlay import TestCommitRejected, author_reason

    secret = f"tests/test_{detail}_zzsecret.py"
    shown = author_reason(TestCommitRejected("TESTS_DO_NOT_FAIL_ON_BASE", secret), True)
    assert shown.startswith("TESTS_DO_NOT_FAIL_ON_BASE: 1 refusal (detail withheld)")
    assert "rename such a class to Test*" in shown
    assert secret not in shown


@FAST
@given(failed=st.sets(NAME, max_size=3), broken=st.sets(NAME, min_size=1, max_size=3))
def test_collection_errors_are_counted_as_failures(failed, broken):
    from cairnwork import failure_evidence

    ids = {f"tests/t_{n}.py::test_x" for n in failed}
    modules = {f"tests/broken_{n}.py" for n in broken}
    run = SimpleNamespace(
        observation=SimpleNamespace(passed=False),
        outcomes=dict.fromkeys(ids, "failed"),
        collect_errors=tuple(modules),
        log_path=os.devnull,
        spec=SimpleNamespace(verifier_id="v"),
        returncode=2,
    )
    (entry,) = failure_evidence.capture([run], home="/nonexistent", account=True)
    assert entry["failed_count"] == len(ids | modules)
    assert set(entry["failed_nodeids"]) == ids | modules


@FAST
@given(owner=st.from_regex(r"[A-Za-z]{2,8}", fullmatch=True), name=NAME)
def test_one_repo_has_one_spelling_however_it_was_typed(owner, name):
    from cairnwork.issue_github import GitHub

    typed = f"{owner}/{name.upper()}"
    assert GitHub("gh", typed).repo == typed.lower()
    assert GitHub("gh", typed.swapcase()).repo == GitHub("gh", typed).repo


@FAST
@given(numbers=st.lists(st.integers(1, 999), min_size=1, max_size=6, unique=True))
def test_a_running_issue_closed_mid_run_is_still_listed(numbers):
    from cairnwork.issue_github import GitHub

    rows = [
        {"number": n, "state": "closed" if i % 2 == 0 else "open"} for i, n in enumerate(numbers)
    ]

    def run(*args, **_k):
        state = args[args.index("--state") + 1]
        return json.dumps([r for r in rows if state in ("all", r["state"])])

    github = GitHub("gh", "o/n")
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(github, "_run", run)
        running = [r["number"] for r in github.issues("cairnwork:running")]
        queued = [r["number"] for r in github.issues("cairnwork:queue")]
    assert running == numbers, "a closed running Issue was never settled"
    assert queued == [r["number"] for r in rows if r["state"] == "open"]


@settings(max_examples=6, deadline=None)
@given(case=st.integers(0, 30), name=NAME)
def test_a_test_removed_from_a_parametrized_class_is_removed_not_dropped(case, name):
    from cairnwork import p2p_collect

    path = "tests/test_c.py"
    cls = "class TestC:\n"
    base = (
        f"{cls}    def test_keep(self):\n        pass\n    def test_{name}x(self):\n        pass\n"
    )
    head = f"{cls}    def test_keep(self):\n        pass\n"
    gone = f"{path}::TestC[{case}]::test_{name}x"
    kept = f"{path}::TestC[{case}]::test_keep"
    extra: dict[str, Any] = {}
    if "exposed" in inspect.signature(p2p_collect.classify).parameters:
        extra = {"exposed": ()}  # the collect-only fact, empty: nothing exposed at run time
    side = p2p_collect.classify(
        {gone, kept}, {kept}, {path}, lambda _p: head, lambda _p: base, **extra
    )
    assert side.removed == {gone}
    assert side.dropped == frozenset()


def _git(repo: Path, *args: str) -> str:
    ident = ("-c", "user.name=p", "-c", "user.email=p@x.invalid")
    done = subprocess.run(["git", *ident, *args], cwd=repo, capture_output=True, check=True)
    return done.stdout.decode().strip()


def _git_reads(count: int) -> int:
    """How many git processes one search starts in a repository of ``count`` source files."""
    from cairnwork import candidate_shadow

    calls: list = []

    class Recording(subprocess.Popen):
        def __init__(self, argv, *a, **k):
            calls.append(argv)
            super().__init__(argv, *a, **k)

    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        repo = Path(top)
        _git(repo, "init", "-q")
        for n in range(count):
            (repo / f"m{n}.py").write_text(f"import os\nX = {n}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "c")
        head = _git(repo, "rev-parse", "HEAD")
        patch.setattr(subprocess, "Popen", Recording)
        assert candidate_shadow.find_shadow_file(repo, head) is None
    return len(calls)


@settings(max_examples=5, deadline=None)
@given(count=st.integers(6, 14))
def test_git_reads_do_not_grow_with_the_number_of_files(count):
    _git_reads(1)  # the first search of a process may start a one-off git probe
    few, many = _git_reads(2), _git_reads(count)
    assert few, "the search read nothing from git"
    assert many == few, f"{many} git reads for {count} files, {few} for 2"


class _Captured(Exception):
    pass


def _prompt(test_commit: str) -> str:
    from cairnwork.workers import agy

    seen: list = []

    def capture(argv, *_a, **_k):
        seen.append(argv[argv.index("-p") + 1])
        raise _Captured

    task = SimpleNamespace(title="t", instructions="i", allowed_files=("a.py",))
    task.test_commit = test_commit
    with tempfile.TemporaryDirectory() as top, pytest.MonkeyPatch.context() as patch:
        work = Path(top, "attempt-p8")
        work.mkdir()
        patch.setattr(agy.shutil, "which", lambda _name: "/nonexistent/agy")
        patch.setattr(agy.subprocess, "Popen", capture)
        with pytest.raises(_Captured):
            agy.AgyWorker().run(work, task)
    return seen[0]


@settings(max_examples=6, deadline=None)
@given(oid=st.from_regex(r"[0-9a-f]{40}", fullmatch=True))
def test_the_agy_worker_is_told_to_work_alone_and_not_to_hunt_hidden_tests(oid):
    hidden, plain = _prompt(oid), _prompt("")
    assert "Work alone" in hidden and "Work alone" in plain
    assert "do not look for" in hidden
    assert "do not look for" not in plain


@pytest.mark.parametrize("mode", [0o600, 0o400, 0o700])
@settings(max_examples=3, deadline=None)
@given(body=NAME)
def test_the_share_step_leaves_a_gitlink_file_named_git_alone(mode, body):
    from cairnwork import account_checkout

    with tempfile.TemporaryDirectory() as top:
        checkout = Path(top, "co")
        checkout.mkdir()
        for name in (".git", "a.txt"):
            (checkout / name).write_text(f"gitdir: {body}\n")
            os.chmod(checkout / name, mode)
        helper = account_checkout.SHARE_HELPER
        subprocess.run([sys.executable, "-I", "-S", "-c", helper, str(checkout)], check=True)
        modes = {n: stat.S_IMODE((checkout / n).stat().st_mode) for n in (".git", "a.txt")}
    assert modes[".git"] == mode, "the top-level .git was changed"
    assert modes["a.txt"] != mode  # the walk did run


@pytest.mark.parametrize("timeout", [0, -1, -0.5, float("inf"), float("nan"), True])
def test_a_server_refuses_a_timeout_that_bounds_nothing(timeout):
    from cairnwork_protocol import ingress

    server = None
    try:
        with pytest.raises(ingress.IngressError) as refused:
            server = ingress.serve("127.0.0.1", 0, "t" * 32, {}, timeout=timeout)
        assert refused.value.code == "INGRESS_TIMEOUT_INVALID"
    finally:
        if server is not None:
            server.server_close()


@pytest.mark.parametrize(
    "timeout", [3601, 1e9, 1e308, 10**400], ids=["just_over", "1e9", "1e308", "no_float"]
)
def test_a_server_refuses_a_timeout_over_the_maximum(timeout):
    from cairnwork_protocol import ingress

    server = None
    try:
        with pytest.raises(ingress.IngressError) as refused:
            server = ingress.serve("127.0.0.1", 0, "t" * 32, {}, timeout=timeout)
        assert refused.value.code == "INGRESS_TIMEOUT_INVALID"
    finally:
        if server is not None:
            server.server_close()


@pytest.mark.parametrize("timeout", [0.5, 1, 3600])
def test_a_server_accepts_a_timeout_up_to_the_maximum(timeout):
    from cairnwork_protocol import ingress

    ingress.serve("127.0.0.1", 0, "t" * 32, {}, timeout=timeout).server_close()


@pytest.mark.parametrize("first", [b"G", b"P"])
def test_a_client_that_trickles_bytes_is_cut_off_by_one_whole_request_deadline(first):
    from cairnwork_protocol import ingress

    server = ingress.serve("127.0.0.1", 0, "t" * 32, {}, timeout=1.0)
    thread = threading.Thread(target=server.serve_forever, args=(0.05,), daemon=True)
    thread.start()
    closed = False
    try:
        with socket.create_connection(("127.0.0.1", server.server_port), timeout=5) as client:
            client.sendall(first)
            client.settimeout(0.2)  # each byte arrives well inside a per-read timeout
            end = time.monotonic() + 20
            while time.monotonic() < end and not closed:
                try:
                    closed = client.recv(1) == b""
                except TimeoutError:
                    try:
                        client.sendall(b"E")
                    except OSError:
                        closed = True
                except OSError:
                    closed = True
    finally:
        server.shutdown()
        thread.join(5)
        server.server_close()
    assert closed, "a byte every 0.2 s held the request far past its deadline"

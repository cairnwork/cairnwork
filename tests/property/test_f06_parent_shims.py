"""F06 properties for commits whose parent lacks the fix's new helper (rewritten black-box).

Family rule: verifier-run bookkeeping and the notary fail closed and stay stable: every later
account spec meets the idle check, a leftover work directory is a WorkspaceError, a historic
notarized verdict survives a Core upgrade, tree cleanup never follows a symlink, and a run's own
exact denials are found even past the summary cap.

Sources: 5c18e1ba2c (#501/#1278), f8d3663513 (#74/#110), cdf91c1ca0 (#38/#40), ad3d89d8cd
(#991/#996). Each property goes through a name that exists at the parent (verifiers._run_all,
Notary, workspace._make_tree_writable, deny_channel.judge); where the parent lacks the fix's
accessor (Evidence.denied) a shim reads the same fact from the summary, which is what the parent
could do.

INEXPRESSIBLE (the fix is a whole new module or needs a live process/sandbox): bac5d5c7a8
(runtime_reach.py), 0810d0e829 (ps listing text), f1ca6a144e (run_scrub.py), a6631b70f1 (real
child process groups), ea55de588b (account_checkout.py), 61b4bbfa24 (mocked ps/proc_pidpath),
aac4e8b2c5 (deny_channel.py), 07fb9dda2b (Notary.bound_to wired into the issue runner).
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

SAFE = st.text(alphabet="abcdefghij0123456789", min_size=1, max_size=8)


class _Account:
    def __init__(self) -> None:
        self.idle_calls = 0

    def require_idle(self) -> None:
        self.idle_calls += 1

    def scrub_stale_runs(self, candidate_tree: Any) -> None:
        pass


def _run_all(root: Path, count: int, account: Any, run_id: str = "run") -> list[int]:
    """verifiers._run_all over `count` stub specs; returns idle_calls seen at each spec."""
    from cairnwork import verifiers

    ctx: Any = SimpleNamespace(
        run_root=root, repo=root, account=account, attempt_id="attempt"
    )
    batch = verifiers._Batch(ctx, "/usr/bin/python3", "candidate", 1, None, "", False)  # type: ignore[arg-type]
    specs = [SimpleNamespace(verifier_id=f"v{i}") for i in range(count)]
    seen: list[int] = []
    counter = iter(range(count))

    @contextmanager
    def uninterrupted(*args: Any, **kwargs: Any):
        yield

    def one(batch: Any, spec: Any, checkout: Any) -> object:
        seen.append(account.idle_calls if account is not None else 0)
        return object()

    # main names a clone opaquely; the parent used f"{run_id}-v{index}": same names for both
    opaque = mock.patch.object(
        verifiers,
        "opaque_clone_id",
        lambda attempt: f"{run_id}-v{next(counter)}",
        create=True,
    )
    with (
        opaque,
        mock.patch.object(verifiers, "unless_interrupted", uninterrupted),
        mock.patch.object(verifiers, "_remove_checkout", lambda *a: None),
        mock.patch.object(
            verifiers,
            "make_account_checkout",
            lambda acct, py, repo, c, work, cid: work / cid,
        ),
        mock.patch.object(
            verifiers,
            "create_attempt_clone",
            lambda repo, commit, work, cid: SimpleNamespace(path=work / cid),
        ),
        mock.patch.object(verifiers, "_run_one", one),
    ):
        verifiers._run_all(batch, specs, run_id)
    return seen


@settings(max_examples=25, deadline=None)
@given(count=st.integers(min_value=1, max_value=6))
def test_account_idle_check_precedes_every_later_spec(count: int) -> None:
    with tempfile.TemporaryDirectory() as tmp:
        account = _Account()
        seen = _run_all(Path(tmp), count, account)
    assert seen == list(range(count)), "spec i must run after i idle checks"
    assert account.idle_calls == count - 1


@settings(max_examples=25, deadline=None)
@given(count=st.integers(min_value=1, max_value=4), data=st.data(), run_id=SAFE)
def test_leftover_work_dir_is_a_workspace_error(
    count: int, data: Any, run_id: str
) -> None:
    from cairnwork.workspace import WorkspaceError

    index = data.draw(st.integers(min_value=0, max_value=count - 1))
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / f"{run_id}-v{index}.work").mkdir()
        raised: BaseException | None = None
        try:
            _run_all(Path(tmp), count, None, run_id)
        except BaseException as exc:  # noqa: BLE001 - the type is the assertion
            raised = exc
    assert isinstance(raised, WorkspaceError), repr(raised)
    assert "\n" not in str(raised)


def _repo(path: Path) -> None:
    def git(*args: str) -> None:
        subprocess.run(["git", "-C", str(path), *args], check=True, capture_output=True)

    path.mkdir()
    git("init", "-q", "-b", "main", "--template=")
    git("config", "user.email", "t@example.invalid")
    git("config", "user.name", "t")
    (path / "src").mkdir()
    (path / "src" / "a.py").write_text("x = 1\n")
    git("add", "-A")
    git("commit", "-q", "-m", "base")
    (path / "src" / "a.py").write_text("x = 2\n")
    git("commit", "-q", "-am", "candidate")


@settings(max_examples=25, deadline=None)
@given(version=st.from_regex(r"[0-9]{1,2}\.[0-9]{1,2}\.[0-9]{1,2}", fullmatch=True))
def test_verified_row_survives_a_core_identity_change(version: str) -> None:
    import cairnwork.notary as notary_module
    from cairnwork.core_request import AcceptanceSpec, VerifierObservation
    from cairnwork.notary import Notary

    other = {
        "schema": "nexus.core.core-identity.v1-experimental",
        "version": f"9.{version}",
    }
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp) / "repo"
        _repo(repo)
        run = lambda *a: subprocess.run(
            ["git", "-C", str(repo), *a], check=True, capture_output=True, text=True
        ).stdout.strip()
        base, head = run("rev-parse", "HEAD~1"), run("rev-parse", "HEAD")
        spec = AcceptanceSpec(
            "task-1", "sha256:" + "c" * 64, ("pytest",), ("src/a.py",), False
        )
        obs = (VerifierObservation("pytest", "artifact-1", "sha256:" + "e" * 64, True),)
        db = Path(tmp) / "n.sqlite"
        verdict = Notary(db).notarize("task-1", "a1", spec, repo, base, head, obs)
        assert verdict.verified
        with mock.patch.object(notary_module, "default_core_identity", lambda: other):
            again = Notary(db).verdict("task-1", "a1", expected_candidate=head)
    assert again is not None and again.verified and again.reason == ""


@settings(max_examples=25, deadline=None)
@given(depth=st.integers(min_value=0, max_value=3), name=SAFE)
def test_make_tree_writable_never_follows_a_symlinked_top(
    depth: int, name: str
) -> None:
    from cairnwork import workspace

    with tempfile.TemporaryDirectory() as tmp:
        outside = Path(tmp) / "outside"
        outside.mkdir()
        sub = outside
        for level in range(depth):
            sub = sub / f"{name}{level}"
            sub.mkdir()
        os.chmod(outside, 0o500)
        link = Path(tmp) / "checkout"
        link.symlink_to(outside, target_is_directory=True)
        try:
            try:
                workspace._make_tree_writable(link)
            except OSError:
                pass  # refusing a symlinked top is fine; changing its target is not
            mode = stat.S_IMODE(os.stat(outside).st_mode)
        finally:
            os.chmod(outside, 0o700)
    assert mode == 0o500, oct(mode)


def _denied(evidence: Any, operation: str, target: str) -> bool:
    """Evidence.denied where it exists; at the parent only the capped summary can answer."""
    if hasattr(evidence, "denied"):
        return bool(evidence.denied(operation, target))
    return f"{operation} {target}" in str(evidence.detail).split(" | ")


@settings(max_examples=25, deadline=None)
@given(extra=st.integers(min_value=0, max_value=5), noise=SAFE)
def test_denial_past_the_summary_cap_is_still_found(extra: int, noise: str) -> None:
    from cairnwork import deny_channel
    from test_deny_channel import line, stream, window

    cap = deny_channel.MAX_LISTED
    lines = [
        line(f"Sandbox: python3.13(7) deny(1) file-read-data /noise/{noise}/{n}")
        for n in range(cap + extra)
    ]
    target = line(
        "Sandbox: python3.13(7) deny(1) file-read-data /private/etc/protocols"
    )
    evidence = deny_channel.judge(stream(*lines, target), window())
    assert evidence.state == "DENIED"
    assert _denied(evidence, "file-read-data", "/private/etc/protocols")
    assert not _denied(evidence, "file-write-data", "/private/etc/protocols")

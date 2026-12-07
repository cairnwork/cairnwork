"""F11: issue runner, pipeline, route and ledger entries refuse what they must not trust.

Every test goes through a public entry (``issue_runner.take`` / ``settle``, ``Intake.submit`` /
``in_flight``, ``pipeline.run_task`` / ``check_task``, ``taskpaths``, ``gitcmd``) and funnels any
failure into one plain ``assert``, so a parent that lacks the behaviour is red by assertion.

CAUGHT (a test fails on the member's parent, passes on main):
  80f683baa7  settle's failure comment does not echo the task's private ``detail``
  d7c19beab2  run_task / run_bound_task refuse a blackbox declaration before the worker
  3f90e01868  check_task rejects protected paths in allowed_files
  bfd13820a0  in_flight reports foreign ledger rows apart from its own count
  0a51d4a794, ef8092fc64, f2398b6e71  take refuses a foreign / odd origin or a multi-branch mirror
  13366f449c  Intake.submit refuses a multi-branch mirror
  007e7fced0  Intake.submit refuses a base that is not in origin/main
  4a9adf7184  check_task_paths: git that cannot run is an error, not "no paths"
  a2d5d88f67  run_git errors carry git's stderr tail without credentials; bad timeout refused

INEXPRESSIBLE through a parent public entry: 03b27ad0b6 (new Evidence.denial_of API),
fc234443da (new attempt_gate module), d93d50c269 and 11f480d03a (verifier-internal run tags),
9560e7a084 and caa74e8292 (need a spawned runner with an installed console script).
"""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

_QUICK = settings(
    max_examples=8,
    deadline=None,
    database=None,
    report_multiple_bugs=False,
    phases=(Phase.explicit, Phase.generate),
)
_TARGETS = {
    "cairnwork.lineage",
    "cairnwork.issue_runner",
    "cairnwork.issue_hook",
    "cairnwork.issue_task",
    "cairnwork.taskpaths",
    "cairnwork.gitcmd",
    "cairnwork.blackbox",
}
_GIT_ENV = {"GIT_ALLOW_PROTOCOL": "file", "GIT_TERMINAL_PROMPT": "0"}
_HEAD = "https://github.com/Example/repo.git"


def _need(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name in _TARGETS and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"parent lacks target module {exc.name}")
        raise


def _git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t",
               GIT_COMMITTER_EMAIL="t@t")  # fmt: skip
    done = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True,
                          timeout=60, check=False)  # fmt: skip
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def _repo(root: Path, name: str = "repo") -> Path:
    repo = root / name
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "src").mkdir()
    (repo / "src" / "a.py").write_text("x = 1\n")
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("def test_a():\n    pass\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "base")
    return repo


def _outcome(call: Any) -> tuple[str, str]:
    """('ok', '') or (exception class name, message): one shape for every entry."""
    try:
        call()
    except BaseException as exc:
        if isinstance(exc, (KeyboardInterrupt, SystemExit)):
            raise
        return type(exc).__name__, f"{getattr(exc, 'code', '')} {exc}"
    return "ok", ""


class _GitHub:
    def __init__(self, number: int = 7) -> None:
        self.repo = "Example/repo"
        self.number = number
        self.labels: list[tuple[int, str, str]] = []
        self.comments: list[tuple[int, str]] = []

    def issues(self, label: str) -> list[dict[str, Any]]:
        return [{"number": self.number}] if label != "cairnwork" else []

    def relabel(self, number: int, add: str, remove: str) -> None:
        self.labels.append((number, add, remove))

    def comment(self, number: int, text: str) -> None:
        self.comments.append((number, text))

    def trust(self, *_args: Any) -> str:
        return ""


class _Intake:
    def __init__(self, state: Path, ledger: Any = None, status: Any = None) -> None:
        self.state = state
        self.ledger = ledger
        self._status = status

    def status(self, **_kw: Any) -> Any:
        return self._status


def _quiet_hook() -> Any:
    """Stop the follow-up hook (a later feature) from running; a parent without it needs none."""
    try:
        hook = importlib.import_module("cairnwork.issue_hook")
    except ModuleNotFoundError:
        return patch.dict(os.environ, {})
    return patch.object(hook, "run_owed", lambda *_a, **_k: None)


def _take_outcome(clone: Path, *, env: dict[str, str] | None = None) -> tuple[str, str]:
    runner = _need("cairnwork.issue_runner")
    with tempfile.TemporaryDirectory(prefix="f11-take-") as temp:
        intake = _Intake(Path(temp))
        github = _GitHub()
        github.issues = lambda _label: []  # type: ignore[method-assign]
        with patch.dict(os.environ, {**_GIT_ENV, **(env or {})}):
            return _outcome(lambda: runner.take(intake, github, clone))


# -- settle: the failure comment ------------------------------------------------------------


@_QUICK
@given(detail=st.text(alphabet="abcdefXYZ0123456789 -_:", min_size=6, max_size=60))
def test_settle_failure_comment_does_not_echo_the_task_detail(*, detail: str) -> None:
    runner = _need("cairnwork.issue_runner")
    secret = f"private-detail:{detail}"
    github = _GitHub()
    github.issues = lambda label: [{"number": 7}] if label != "cairnwork" else []  # type: ignore[method-assign]
    with tempfile.TemporaryDirectory(prefix="f11-settle-") as temp:
        state = Path(temp)
        key = f"gh:Example/repo#7:{'a' * 16}"
        bound = SimpleNamespace(task_id="t" * 8, idempotency_key=key, card_hash=key + "x",
                                status="FAILED")  # fmt: skip
        ledger = SimpleNamespace(get=lambda **_kw: bound)
        status = {
            "status": "FAILED",
            "task_id": "t" * 8,
            "detail": secret,
            "core_verified": False,
        }
        intake = _Intake(state, ledger, status)
        runner._remember(intake, "Example/repo", 7, "t" * 8, "a" * 64)
        with _quiet_hook():
            out = _outcome(lambda: runner.settle(intake, github, state))
    posted = "\n".join(text for _n, text in github.comments)
    assert out == ("ok", ""), out
    assert github.comments, "the failure was not reported on the Issue"
    assert secret not in posted
    assert detail not in posted


@_QUICK
@given(number=st.integers(min_value=1, max_value=10**6), corrupt=st.booleans())
def test_settle_without_a_readable_owned_row_changes_nothing(
    *, number: int, corrupt: bool
) -> None:
    runner = _need("cairnwork.issue_runner")
    ownership = _need("cairnwork.ownership")
    with tempfile.TemporaryDirectory(prefix="f11-ledger-") as temp:
        state = Path(temp)
        path = state / "ownership.sqlite"
        ledger = ownership.OwnershipLedger(path)
        if corrupt:
            path.write_bytes(b"not a sqlite ledger")
        intake = _Intake(state, ledger)
        github = _GitHub(number)
        github.issues = lambda label: (
            [{"number": number}] if label != "cairnwork" else []
        )  # type: ignore[method-assign]
        runner._remember(intake, "Example/repo", number, "task", "a" * 64)
        with _quiet_hook():
            result = runner.settle(intake, github, state)
    assert len(result) == 1 and "error" in result[0] and "pr" not in result[0]
    assert github.labels == [] and github.comments == []


# -- take: lineage of the clone -------------------------------------------------------------


@_QUICK
@given(
    owner=st.sampled_from(["Other", "evil", "Example2"]),
    name=st.sampled_from(["repo", "x"]),
)
def test_take_refuses_a_clone_whose_origin_is_another_repository(
    *, owner: str, name: str
) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-lin-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", f"https://github.com/{owner}/{name}.git")
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_REPOSITORY_MISMATCH" in msg, (kind, msg)


@_QUICK
@given(url=st.sampled_from(["http://github.com/Example/repo.git",
                            "https://user:tok@github.com/Example/repo.git",
                            "git@github.com:Example/repo.git", "/tmp/nowhere"]))  # fmt: skip
def test_take_refuses_an_origin_that_is_not_a_plain_https_url(*, url: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-url-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", url)
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_REMOTE_UNKNOWN" in msg, (kind, msg)


@_QUICK
@given(
    refspec=st.sampled_from(
        [
            "+refs/heads/*:refs/remotes/origin/*",
            "",
            "+refs/heads/dev:refs/remotes/origin/dev",
        ]
    )
)
def test_take_refuses_a_clone_that_is_not_single_branch(*, refspec: str) -> None:
    with tempfile.TemporaryDirectory(prefix="f11-sb-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", _HEAD)
        _git(clone, "config", "--unset-all", "remote.origin.fetch")
        if refspec:
            _git(clone, "config", "remote.origin.fetch", refspec)
        kind, msg = _take_outcome(clone)
    assert kind == "RuntimeError" and "LINEAGE_MIRROR_NOT_SINGLE_BRANCH" in msg, (
        kind,
        msg,
    )


def test_take_ignores_an_origin_url_spoofed_through_the_environment() -> None:
    with tempfile.TemporaryDirectory(prefix="f11-spoof-") as temp:
        clone = _repo(Path(temp))
        _git(clone, "remote", "add", "origin", "https://github.com/Other/repo.git")
        _git(
            clone,
            "config",
            "remote.origin.fetch",
            "+refs/heads/main:refs/remotes/origin/main",
        )
        spoof = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "remote.origin.url",
                 "GIT_CONFIG_VALUE_0": _HEAD}  # fmt: skip
        kind, msg = _take_outcome(clone, env=spoof)
    assert kind == "RuntimeError" and "LINEAGE_REPOSITORY_MISMATCH" in msg, (kind, msg)


# -- Intake.submit: mirror and base ---------------------------------------------------------


def _submit_fixture(
    root: Path, **config: Any
) -> tuple[Any, Path, dict[str, Any], Path]:
    intake_mod = _need("cairnwork.intake")
    repo = _repo(root, "origin")
    mirror = root / "mirror"
    _git(
        root,
        "clone",
        "-q",
        "--single-branch",
        "--branch",
        "main",
        str(repo),
        str(mirror),
    )
    state = root / "state"
    intake = intake_mod.Intake(state)
    intake.set_accepting(True)
    (state / "config.json").write_text(json.dumps({"mirror": str(mirror), **config}))
    payload = {
        "idempotency_key": "f11-route", "card_hash": "f11-route-card", "title": "fix",
        "instructions": "fix it", "repo": str(repo),
        "base_commit": _git(repo, "rev-parse", "HEAD"), "allowed_files": ["src/a.py"],
        "verifiers": [["pytest", ["python3", "-m", "pytest", "tests/test_a.py"]]],
    }  # fmt: skip
    return intake, mirror, payload, repo


@pytest.mark.parametrize("category", ["wildcard", "no refspec", "extra local", "extra origin",
                                      "other remote", "second remote"])  # fmt: skip
def test_submit_refuses_a_multi_branch_mirror(category: str) -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-sub-") as temp, \
            patch.object(intake_mod, "_spawn", lambda *_a, **_k: None), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        intake, mirror, payload, _repo_path = _submit_fixture(Path(temp))
        head = _git(mirror, "rev-parse", "HEAD")
        if category == "wildcard":
            _git(
                mirror,
                "config",
                "remote.origin.fetch",
                "+refs/heads/*:refs/remotes/origin/*",
            )
        elif category == "no refspec":
            _git(mirror, "config", "--unset-all", "remote.origin.fetch")
        elif category == "extra local":
            _git(mirror, "update-ref", "refs/heads/hidden", head)
        elif category == "extra origin":
            _git(mirror, "update-ref", "refs/remotes/origin/hidden", head)
        elif category == "other remote":
            _git(mirror, "update-ref", "refs/remotes/upstream/hidden", head)
        else:
            _git(mirror, "remote", "add", "upstream", str(mirror))
            _git(
                mirror,
                "config",
                "remote.upstream.fetch",
                "+refs/heads/*:refs/remotes/upstream/*",
            )
            _git(mirror, "update-ref", "refs/remotes/upstream/main", head)
        kind, msg = _outcome(lambda: intake.submit(payload))
        count = intake.in_flight()["count"]
    assert kind == "RuntimeError" and "LINEAGE_MIRROR_NOT_SINGLE_BRANCH" in msg, (
        kind,
        msg,
    )
    assert count == 0


def test_submit_refuses_a_base_that_is_not_in_origin_main() -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-base-") as temp, \
            patch.object(intake_mod, "_spawn", lambda *_a, **_k: None), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        root = Path(temp)
        intake, mirror, payload, repo = _submit_fixture(root, require_base_on_main=True)
        _git(repo, "checkout", "-q", "-b", "hidden")
        (repo / "src" / "a.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "hidden")
        payload["base_commit"] = _git(repo, "rev-parse", "HEAD")
        _git(repo, "checkout", "-q", "main")
        _git(mirror, "remote", "set-url", "origin", str(repo))
        kind, msg = _outcome(lambda: intake.submit(payload))
        count = intake.in_flight()["count"]
    assert kind != "ok", "a commit outside origin/main was bound"
    assert "BASE_NOT_ON_MAIN" in msg or "ORIGIN_FETCH_FAILED" in msg, (kind, msg)
    assert count == 0


# -- ledger: foreign rows ------------------------------------------------------------------


@_QUICK
@given(key=st.text(alphabet="abcdefgh", min_size=1, max_size=8))
def test_in_flight_reports_foreign_rows_apart_from_its_own_count(*, key: str) -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-inf-") as temp:
        state = Path(temp) / "state"
        state.mkdir()
        intake = intake_mod.Intake(state)
        before = intake.in_flight()
        bound = intake.ledger.bind(key, {"a": 1}, "nexus-new", "c" * 8)
        after = intake.in_flight()
    task_id = bound.record.task_id
    assert before.get("foreign_task_ids") == []
    assert task_id in (after.get("foreign_task_ids") or [])
    assert task_id not in after["task_ids"] and after["count"] == 0


# -- pipeline -------------------------------------------------------------------------------


def _spec(repo: Path, **over: Any) -> Any:
    pipeline = _need("cairnwork.pipeline")
    verify = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_a.py")),)
    return pipeline.TaskSpec(
        "k1", "card-k1", "t", "i", repo, _git(repo, "rev-parse", "HEAD"),
        over.pop("allowed_files", ("src/a.py",)), verify, **over,
    )  # fmt: skip


@pytest.mark.parametrize("test_commit", ["", "a" * 40])
def test_run_task_and_run_bound_task_refuse_a_blackbox_before_the_worker(
    test_commit: str,
) -> None:
    pipeline = _need("cairnwork.pipeline")
    bb = _need("cairnwork.blackbox")
    ownership = _need("cairnwork.ownership")
    from cairnwork.journal import Journal
    from cairnwork.notary import Notary
    from cairnwork.workers import WorkerDefaults

    calls: list[int] = []

    class Counting(WorkerDefaults):
        def run(self, workdir: Path, task: Any) -> None:
            calls.append(1)

    decl = bb.Declaration(
        "f" * 64,
        (bb.Check("add", "calc", "add", (bb.Case("c1", "[2,3]", "{}", "5"),)),),
    )
    with tempfile.TemporaryDirectory(prefix="f11-bb-") as temp:
        root = Path(temp)
        spec = _spec(_repo(root), test_commit=test_commit, blackbox=decl)
        stores = {
            "ledger": ownership.OwnershipLedger(root / "own.sqlite"),
            "notary": Notary(root / "notary.sqlite"),
            "journal": Journal(root / "j.sqlite"),
            "worker": Counting(),
            "run_root": root / "runs",
        }
        first = _outcome(lambda: pipeline.run_task(spec, **stores))
        bound = stores["ledger"].bind(spec.idempotency_key, spec.request(), ownership.OWNER,
                                      spec.card_hash)  # fmt: skip
        second = _outcome(
            lambda: pipeline.run_bound_task(spec, bound.record.task_id, **stores)
        )
        status = stores["ledger"].get(task_id=bound.record.task_id).status
    assert first[0] == "TaskRejected" and "BAD_BLACKBOX" in first[1], first
    assert second[0] == "TaskRejected" and "BAD_BLACKBOX" in second[1], second
    assert calls == [] and status == "BOUND"


@_QUICK
@given(
    name=st.sampled_from([".github/workflows/x.yml", "uv.lock", ".github/CODEOWNERS"])
)
def test_check_task_rejects_every_protected_path(*, name: str) -> None:
    task = _need("cairnwork.issue_task")
    pipeline = _need("cairnwork.pipeline")
    with tempfile.TemporaryDirectory(prefix="f11-prot-") as temp:
        spec = _spec(_repo(Path(temp)), allowed_files=(name,))
        kind, msg = _outcome(lambda: pipeline.check_task(spec))
    assert task.is_protected(name)
    assert kind == "TaskRejected", (kind, msg)


# -- taskpaths and gitcmd -------------------------------------------------------------------


def test_check_task_paths_treats_git_that_cannot_run_as_an_error() -> None:
    paths = _need("cairnwork.taskpaths")
    with tempfile.TemporaryDirectory(prefix="f11-tp-") as temp:
        repo = _repo(Path(temp))
        base = _git(repo, "rev-parse", "HEAD")
        gone = (
            Path(temp) / "not-a-directory"
        )  # git cannot start there: it did not run at all
        started = _outcome(
            lambda: paths.check_task_paths(repo, base, ("src/a.py",), ())
        )
        missing = _outcome(
            lambda: paths.check_task_paths(gone, base, ("src/a.py",), ())
        )
    assert started == ("ok", "")
    assert missing[0] == "RuntimeError", missing


def test_run_git_error_keeps_git_stderr_but_not_the_credential() -> None:
    gitcmd = _need("cairnwork.gitcmd")
    secret = "SECRETPASSWORD"
    with tempfile.TemporaryDirectory(prefix="f11-rg-") as temp:
        repo = _repo(Path(temp))
        kind, msg = _outcome(lambda: gitcmd.run_git(repo, "show-ref", "--verify",
                                                    f"x://u:{secret}@h/p"))  # fmt: skip
    assert kind != "ok"
    assert secret not in msg
    assert "not a valid ref" in msg, msg


@_QUICK
@given(timeout=st.sampled_from([0, -1, -0.5]))
def test_run_git_refuses_a_non_positive_timeout(*, timeout: float) -> None:
    gitcmd = _need("cairnwork.gitcmd")
    with tempfile.TemporaryDirectory(prefix="f11-to-") as temp:
        repo = _repo(Path(temp))
        kind, msg = _outcome(lambda: gitcmd.run_git(repo, "status", timeout=timeout))
    assert kind == "ValueError", (kind, msg)

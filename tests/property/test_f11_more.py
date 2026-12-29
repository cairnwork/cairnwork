"""F11 (more): run tags, submit path checks, trust re-check, base lineage, route spawn, skips.

Each test goes through a public entry of the module and ends in a plain ``assert``, so a parent
that lacks the behaviour is red by assertion, not by a missing name.

CAUGHT (a test fails on the member's parent, passes on main):
  11f480d03a  proc_cwd.attempt_dirs finds ``-s-v<n>`` and legacy ``-b2-v<n>`` run dirs
  9560e7a084  Intake.submit refuses an allowed file under a missing/non-directory parent and a
              verifier target absent from the base
  fc234443da  take re-reads the Issue right before dispatch and skips a changed one
  f2398b6e71  the PR step refuses a base commit that is not in origin/main before pushing
  caa74e8292  the route runner is spawned with ``-I`` and cwd = the state directory
  d93d50c269  all-environment-skip candidate with no deferred tests is compared with one base run

UNPORTABLE: 03b27ad0b6 (Evidence.denial_of is a new API; ``denied`` is unchanged, so the parent has
no behaviour to be red; the guard below only runs where the method exists).
"""

from __future__ import annotations

import inspect
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from f11_common import (
    _GIT_ENV,
    _HEAD,
    _QUICK,
    _git,
    _GitHub,
    _need,
    _outcome,
    _repo,
    _submit_fixture,
)
from hypothesis import given
from hypothesis import strategies as st

_ATTEMPT = st.from_regex(r"[a-z][a-z0-9]{0,8}-[0-9]{1,3}", fullmatch=True)


# -- 11f480d03a: run dir tags ---------------------------------------------------------------


@_QUICK
@given(
    attempt=_ATTEMPT,
    tag=st.sampled_from(["v", "s", "b2"]),
    num=st.sampled_from(["1", "12", "bb"]),
    suffix=st.sampled_from(["", ".work", ".priv"]),
)
def test_attempt_dirs_finds_second_seed_run_dirs(
    *, attempt: str, tag: str, num: str, suffix: str
) -> None:
    proc = _need("cairnwork.proc_cwd")
    with tempfile.TemporaryDirectory(prefix="f11-tag-") as temp:
        root = Path(temp)
        mine = root / f"{attempt}-{tag}-v{num}{suffix}"
        stranger = root / f"{attempt}-z-v{num}{suffix}"  # not a run tag
        mine.mkdir()
        stranger.mkdir()
        found = proc.attempt_dirs([root], attempt)
        assert Path(os.path.realpath(mine)) in found, (tag, found)
        assert Path(os.path.realpath(stranger)) not in found


# -- Intake.submit: paths and spawn ---------------------------------------------------------


@pytest.mark.parametrize("case", ["missing parent", "file as parent", "missing target", "ok"])
def test_submit_checks_paths_against_the_base_tree(case: str) -> None:
    intake_mod = _need("cairnwork.intake")
    with tempfile.TemporaryDirectory(prefix="f11-paths-") as temp, \
            patch.object(intake_mod, "_spawn", lambda *_a, **_k: None), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        intake, _mirror, payload, _repo_path = _submit_fixture(Path(temp))
        if case == "missing parent":
            payload["allowed_files"] = ["newdir/b.py"]
        elif case == "file as parent":
            payload["allowed_files"] = ["src/a.py/b.py"]
        elif case == "missing target":
            payload["verifiers"] = [["pytest", ["python3", "-m", "pytest", "tests/test_gone.py"]]]
        kind, msg = _outcome(lambda: intake.submit(payload))
        count = intake.in_flight()["count"]
    if case == "ok":
        assert kind == "ok", (kind, msg)
        return
    assert kind != "ok", "a path the base tree cannot hold was bound"
    assert "TASK_PATH" in msg or "TASK_VERIFIER_TARGET_MISSING" in msg, (kind, msg)
    assert count == 0


def test_submit_starts_the_route_runner_isolated_in_the_state_dir() -> None:
    intake_mod = _need("cairnwork.intake")
    spawned: list[tuple[list[str], dict[str, Any]]] = []

    def spy(argv: list[str], **kw: Any) -> None:
        spawned.append((argv, kw))

    with tempfile.TemporaryDirectory(prefix="f11-spawn-") as temp, \
            patch.object(intake_mod, "_spawn", spy), \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        intake, _mirror, payload, _repo_path = _submit_fixture(Path(temp))
        kind, msg = _outcome(lambda: intake.submit(payload))
        state = intake.state
    assert kind == "ok", (kind, msg)
    assert len(spawned) == 1, spawned
    argv, kw = spawned[0]
    assert "-I" in argv[:3], argv  # the caller's tree cannot shadow packages
    assert kw.get("cwd") is not None and Path(kw["cwd"]) == state, kw.get("cwd")


# -- take and the PR step -------------------------------------------------------------------

_BODY = "Bug\n\n```eia-task\n" + json.dumps({
    "difficulty": "easy", "allowed_files": ["src/a.py"],
    "verification": ["python3 -m pytest -q tests/test_a.py"], "capability_ids": ["x"],
}) + "\n```\n"  # fmt: skip


class _TakeIntake:
    def __init__(self, state: Path) -> None:
        self.state = state
        self.submitted: list[dict[str, Any]] = []
        ownership = _need("cairnwork.ownership")

        def get(**_kw: Any) -> Any:
            raise ownership.OwnershipUnknown("none")

        self.ledger = SimpleNamespace(get=get)

    def config(self) -> dict[str, Any]:
        return {"test_roots": ["tests"]}

    def submit(self, payload: dict[str, Any]) -> dict[str, Any]:
        self.submitted.append(payload)
        return {"task_id": "t0000001", "duplicate": False}


class _Gh(_GitHub):
    def __init__(self, runner: Any, now: dict[str, Any], issue: dict[str, Any]) -> None:
        super().__init__(7)
        self.runner, self.now, self.issue = runner, now, issue

    def issues(self, label: str) -> list[dict[str, Any]]:
        return [self.issue] if label == self.runner.QUEUE else []

    def current(self, _number: int) -> dict[str, Any]:
        return self.now


def _origin_clone(root: Path) -> Path:
    clone = _repo(root)
    _git(clone, "remote", "add", "origin", _HEAD)
    _git(clone, "config", "remote.origin.fetch", "+refs/heads/main:refs/remotes/origin/main")
    _git(clone, "update-ref", "refs/remotes/origin/main", "HEAD")
    return clone


def _offline_git(runner: Any, log: list[tuple[str, ...]]) -> Any:
    def run(repo: Path, *args: str, **_kw: Any) -> str:
        log.append(args)
        return "" if {"fetch", "push"} & set(args) else _git(repo, *args)

    return patch.object(runner, "_git", run)


@pytest.mark.parametrize("changed", [True, False])
def test_take_rereads_the_issue_before_dispatch(changed: bool) -> None:
    runner = _need("cairnwork.issue_runner")
    issue = {"number": 7, "title": "t", "body": _BODY}
    now = {"title": "t", "body": _BODY + ("more\n" if changed else "")}
    with tempfile.TemporaryDirectory(prefix="f11-trust-") as temp, \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        root = Path(temp)
        clone = _origin_clone(root)
        intake = _TakeIntake(root / "state")
        (root / "state").mkdir()
        github = _Gh(runner, now, issue)
        with _offline_git(runner, []):
            result = _outcome(lambda: runner.take(intake, github, clone))
    assert result == ("ok", ""), result
    if changed:
        assert intake.submitted == [], "a changed Issue was dispatched"
    else:
        assert intake.submitted, "an unchanged Issue was not dispatched"


def _pr_fixture(root: Path, *, on_main: bool) -> tuple[Path, str, str]:
    clone = _origin_clone(root)
    main = _git(clone, "rev-parse", "HEAD")
    if not on_main:
        _git(clone, "checkout", "-q", "-b", "hidden")
        (clone / "tests" / "test_h.py").write_text("x = 1\n")
        _git(clone, "add", "-A")
        _git(clone, "commit", "-q", "-m", "hidden")
    base = _git(clone, "rev-parse", "HEAD")
    (clone / "src" / "a.py").write_text("x = 2\n")
    _git(clone, "commit", "-q", "-am", "fix")
    cand = _git(clone, "rev-parse", "HEAD")
    assert main
    return clone, base, cand


@pytest.mark.parametrize("on_main", [True, False])
def test_the_pr_step_refuses_a_base_outside_origin_main(on_main: bool) -> None:
    runner = _need("cairnwork.issue_runner")
    with tempfile.TemporaryDirectory(prefix="f11-pr-") as temp, \
            patch.dict(os.environ, _GIT_ENV):  # fmt: skip
        root = Path(temp)
        clone, base, cand = _pr_fixture(root, on_main=on_main)
        request = SimpleNamespace(base_commit=base, test_commit="", allowed_files=("src/a.py",))
        notary = SimpleNamespace(bound_to=lambda *_a: True, verdict=lambda *_a, **_k: None)
        intake = SimpleNamespace(load_request=lambda _t: request, notary=notary)
        github = _GitHub()
        github.gh = "gh"  # type: ignore[attr-defined]
        github.find_pr = lambda *_a: None  # type: ignore[attr-defined]
        github.draft_pr = lambda *_a: "https://x/pr/1"  # type: ignore[attr-defined]
        status = {"attempt_id": "a-1", "candidate_commit": cand, "task_id": "t0000001"}
        log: list[tuple[str, ...]] = []
        with _offline_git(runner, log), patch.object(runner, "_verify_origin", lambda *_a: None):
            kind, msg = _outcome(lambda: runner._open_pr(intake, github, clone, 7, status))
    pushed = any("push" in args for args in log)
    if on_main:
        assert kind == "ok" and pushed, (kind, msg)
    else:
        assert not pushed, "a branch built on a commit outside origin/main was pushed"
        assert kind != "ok", msg


# -- d93d50c269 and 03b27ad0b6 --------------------------------------------------------------

_NODE = "tests/test_a.py::test_a"


def _env_run(reason: int = 0, outcome: str = "skipped", log: Path | None = None) -> Any:
    se = _need("cairnwork.skip_evidence")
    return SimpleNamespace(
        spec=SimpleNamespace(verifier_id="v1", collect_only=False), returncode=0, recorded=True,
        timed_out=False, mutated=(), survivors=0, forged=(), log_too_big=False,
        report_too_big=False,
        collection_finished=True, collected=(_NODE,), outcomes={_NODE: outcome},
        skips={_NODE: ("marker", se.ENV_SKIP_REASONS[reason])}, log_path=log,
    )  # fmt: skip


@pytest.mark.parametrize("candidate", ["skipped", "passed"])
def test_all_skip_candidate_without_deferred_tests_is_compared_with_one_base_run(
    candidate: str,
) -> None:
    se = _need("cairnwork.skip_evidence")
    deferred = _need("cairnwork.deferred_tests")
    calls: list[tuple[Any, ...]] = []
    with tempfile.TemporaryDirectory(prefix="f11-skip-") as temp:
        root = Path(temp)
        repo = _repo(root)
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "src" / "a.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "judged")
        judged = _git(repo, "rev-parse", "HEAD")
        (root / "b").mkdir()

        def fake(_ctx: Any, commit: str, _specs: Any, attempt: str, deny: bool = False) -> list:
            calls.append((commit, deny, attempt))
            return [_env_run(log=root / "b" / "verifier.log")]

        task = SimpleNamespace(repo=repo, base_commit=base)
        kwargs: dict[str, Any] = {}
        if "base" in inspect.signature(se.raise_for_env_skips).parameters:
            kwargs["base"] = (SimpleNamespace(attempt_id="a"), ())
        code = None
        with patch.object(se, "run_verifiers", fake, create=True):
            try:
                se.raise_for_env_skips([_env_run(outcome=candidate)], task, judged, None, (), True,
                                       **kwargs)  # fmt: skip
            except deferred.BaseUncomparable as raised:
                code = raised.comparison.code
    if candidate == "skipped":
        assert code == "TESTS_SKIPPED_ENVIRONMENT", code
        assert calls == [(base, True, "a-x")], calls
    else:
        assert code is None and calls == [], (code, calls)


@_QUICK
@given(
    state=st.sampled_from(["DENIED", "CLEAN", "UNAVAILABLE"]),
    target=st.sampled_from(["/a", "/b", "vfs.disk-space"]),
    other=st.sampled_from(["/a", "/b", "vfs.disk-space"]),
    listed=st.booleans(),
)
def test_denial_of_answers_denied_or_unknown(
    *, state: str, target: str, other: str, listed: bool
) -> None:
    judge = _need("cairnwork.deny_judge")
    if not hasattr(judge.Evidence, "denial_of"):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("parent lacks Evidence.denial_of")
        raise AssertionError("Evidence.denial_of is missing")
    denials = frozenset({("file-read-data", target)}) if listed else frozenset()
    evidence = judge.Evidence(state, denials=denials)
    got = evidence.denial_of("file-read-data", other)
    want = "DENIED" if state == "DENIED" and listed and other == target else "UNKNOWN"
    assert got == want, (state, listed, target, other, got)

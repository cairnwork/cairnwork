"""Shared helpers for the F11 property tests (not collected: the name has no test_ prefix)."""

from __future__ import annotations

import importlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import Phase, settings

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
    except ModuleNotFoundError as exc:
        if exc.name == "cairnwork.issue_hook" and os.environ.get("PROP_PARENT_MODE") == "1":
            return patch.dict(os.environ, {})
        raise
    return patch.object(hook, "run_owed", lambda *_a, **_k: None)


def _take_outcome(clone: Path, *, env: dict[str, str] | None = None) -> tuple[str, str]:
    runner = _need("cairnwork.issue_runner")
    with tempfile.TemporaryDirectory(prefix="f11-take-") as temp:
        intake = _Intake(Path(temp))
        github = _GitHub()
        github.issues = lambda _label: []  # type: ignore[method-assign]
        with patch.dict(os.environ, {**_GIT_ENV, **(env or {})}):
            return _outcome(lambda: runner.take(intake, github, clone))


def _submit_fixture(root: Path, **config: Any) -> tuple[Any, Path, dict[str, Any], Path]:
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


def _spec(repo: Path, **over: Any) -> Any:
    pipeline = _need("cairnwork.pipeline")
    verify = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_a.py")),)
    return pipeline.TaskSpec(
        "k1", "card-k1", "t", "i", repo, _git(repo, "rev-parse", "HEAD"),
        over.pop("allowed_files", ("src/a.py",)), verify, **over,
    )  # fmt: skip

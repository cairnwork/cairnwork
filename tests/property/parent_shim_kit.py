"""Helpers for the *_parent_shims property files (F09/F10): a tiny real git repo builder and a
signature shim, so one property runs on main and on a bug-fix commit's parent, whose public
entries (p2p _probe / run_plan / base_env_check) took other argument lists."""

from __future__ import annotations

import inspect
import os
import subprocess
from collections.abc import Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_ENV = {
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@example.invalid",
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
}  # fmt: skip


def git(cwd: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")} | _ENV
    done = subprocess.run(
        ["git", *args], cwd=cwd, env=env, capture_output=True, text=True, check=False
    )
    if done.returncode:
        raise RuntimeError(f"git {args}: {done.stderr}")
    return done.stdout.strip()


def new_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    git(path, "init", "-q", "-b", "main", "--template=")
    return path


def commit(
    repo: Path, files: Mapping[str, str], links: Mapping[str, str] | None = None
) -> str:
    """Write ``files`` (and symlinks ``links``: path -> target), commit, return the commit id."""
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    for name, target in (links or {}).items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        os.symlink(target, repo / name)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "--allow-empty", "-m", "c")
    return git(repo, "rev-parse", "HEAD")


def call_named(fn: Callable[..., Any], **avail: Any) -> Any:
    """Call ``fn`` giving each parameter the value of the same name in ``avail``; a parameter
    with a default that ``avail`` lacks keeps it, a required one that is missing is an error."""
    kwargs = {}
    for name, param in inspect.signature(fn).parameters.items():
        if name in avail:
            kwargs[name] = avail[name]
        elif (
            param.default is inspect.Parameter.empty
            and param.kind is param.POSITIONAL_OR_KEYWORD
        ):
            raise TypeError(
                f"shim cannot supply {name!r} to {getattr(fn, '__name__', fn)}"
            )
    return fn(**kwargs)


def run_record(log_path: str = "", **over: Any) -> SimpleNamespace:
    """A VerifierRun stand-in carrying every field the p2p probe reads, over clean defaults."""
    base: dict[str, Any] = dict(  # noqa: C408 
        forged=False, timed_out=False, survivors=0, mutated=(), report_too_big=False,
        log_too_big=False, recorded=True, collection_finished=True, outcomes={}, collect_errors=(),
        collect_skipped=(), teardown_errors=(), returncode=0, collected=(), log_path=log_path,
        spec=SimpleNamespace(collect_only=False),
    )  # fmt: skip
    return SimpleNamespace(**(base | over))

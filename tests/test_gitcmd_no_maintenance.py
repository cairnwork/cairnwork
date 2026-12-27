"""A commit or fetch through gitcmd leaves no ``git maintenance run --auto --detach`` behind (#565).

The detached process adds and removes lock files under ``.git/objects`` while the caller walks,
copies or removes the repository. git names every command it starts in the trace2 target, which it
reads from the user's configuration: gitcmd drops GIT_TRACE with the other GIT_* variables.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

from cairnwork.gitcmd import run_git
from cairnwork_attest.publish import _git

COMMIT = ("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "--allow-empty", "-m", "x")


@pytest.fixture
def traced(tmp_path: Path, monkeypatch) -> tuple[Path, Path, Path]:
    source, repo, trace = tmp_path / "source", tmp_path / "repo", tmp_path / "trace.log"
    for path in (source, repo):
        subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(source), *COMMIT], check=True)
    (tmp_path / ".gitconfig").write_text(f"[trace2]\n\tnormalTarget = {trace}\n")
    for key in [k for k in os.environ if k.startswith("GIT_")]:
        monkeypatch.delenv(key)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    return source, repo, trace


def _plain(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True)


@pytest.mark.parametrize("run, starts", [(_plain, True), (run_git, False), (_git, False)])
@pytest.mark.parametrize("command", ["commit", "fetch"])
def test_only_plain_git_starts_background_maintenance(traced, run, starts, command) -> None:
    source, repo, trace = traced
    run(repo, *(COMMIT if command == "commit" else ("fetch", "-q", str(source), "HEAD")))
    text = trace.read_text()
    assert f" {command} " in text  # the trace saw the command itself
    assert ("maintenance run --auto" in text) is starts

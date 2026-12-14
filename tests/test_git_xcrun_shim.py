"""The macOS /usr/bin/git xcrun trampoline is resolved once; every doubt keeps the trampoline."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import Any

import pytest

from cairnwork import gitversion

REAL = "/Library/Developer/CommandLineTools/usr/bin/git"


@pytest.fixture(autouse=True)
def _fresh_cache():
    gitversion.git_executable.cache_clear()
    yield
    gitversion.git_executable.cache_clear()


def _setup(
    monkeypatch,
    *,
    platform="darwin",
    which: str | None = "/usr/bin/git",
    run: Any = None,
    exists=True,
):
    calls: list[list[str]] = []

    def fake_run(argv, **kwargs):
        calls.append(list(argv))
        assert kwargs.get("timeout") == gitversion._TIMEOUT
        if callable(run):
            return run(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=REAL + "\n", stderr="")

    monkeypatch.setattr(sys, "platform", platform)
    monkeypatch.setattr(shutil, "which", lambda name: which)
    monkeypatch.setattr(gitversion.subprocess, "run", fake_run)
    monkeypatch.setattr(os.path, "isfile", lambda p: exists and p == REAL)
    monkeypatch.setattr(os, "access", lambda p, mode: exists and p == REAL)
    return calls


def test_darwin_trampoline_resolves_once_to_real_git(monkeypatch):
    calls = _setup(monkeypatch)
    assert gitversion.git_executable() == REAL
    assert gitversion.git_executable() == REAL
    assert calls == [["/usr/bin/xcrun", "--find", "git"]]


@pytest.mark.parametrize(
    ("platform", "which"),
    [
        ("linux", "/usr/bin/git"),
        ("darwin", "/opt/homebrew/bin/git"),
        ("darwin", "/usr/local/bin/git"),
    ],
)
def test_other_paths_and_platforms_are_unchanged(monkeypatch, platform, which):
    calls = _setup(monkeypatch, platform=platform, which=which)
    assert gitversion.git_executable() == which
    assert calls == []


def _raise(exc):
    def run(argv):
        raise exc

    return run


@pytest.mark.parametrize(
    "run",
    [
        lambda argv: subprocess.CompletedProcess(argv, 1, stdout=REAL, stderr="xcrun: error"),
        lambda argv: subprocess.CompletedProcess(argv, 0, stdout="", stderr=""),
        lambda argv: subprocess.CompletedProcess(argv, 0, stdout="usr/bin/git\n", stderr=""),
        lambda argv: subprocess.CompletedProcess(argv, 0, stdout="/usr/bin/git\n", stderr=""),
        _raise(FileNotFoundError("/usr/bin/xcrun")),
        _raise(subprocess.TimeoutExpired(["xcrun"], 10)),
    ],
    ids=["nonzero", "empty", "relative", "self", "no-xcrun", "timeout"],
)
def test_any_xcrun_doubt_keeps_the_trampoline(monkeypatch, run):
    _setup(monkeypatch, run=run)
    assert gitversion.git_executable() == "/usr/bin/git"


def test_missing_or_non_executable_target_keeps_the_trampoline(monkeypatch):
    _setup(monkeypatch, exists=False)
    assert gitversion.git_executable() == "/usr/bin/git"


def test_missing_git_still_raises(monkeypatch):
    _setup(monkeypatch, which=None)
    with pytest.raises(gitversion.GitVersionError):
        gitversion.git_executable()


@pytest.mark.skipif(
    sys.platform != "darwin" or shutil.which("git") != "/usr/bin/git", reason="host"
)
def test_real_host_resolution_is_the_same_git(monkeypatch):
    resolved = gitversion.git_executable()
    shim = subprocess.run(["/usr/bin/git", "--version"], capture_output=True, text=True, check=True)
    real = subprocess.run([resolved, "--version"], capture_output=True, text=True, check=True)
    assert real.stdout == shim.stdout
    exec_shim = subprocess.run(
        ["/usr/bin/git", "--exec-path"], capture_output=True, text=True, check=True
    )
    exec_real = subprocess.run(
        [resolved, "--exec-path"], capture_output=True, text=True, check=True
    )
    assert exec_real.stdout == exec_shim.stdout

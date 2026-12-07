# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""Shared helpers for the test_inv_fs* invariant tests (no tests here).

Every helper process: own session (start_new_session=True), wall-clock bounded, killed with
os.killpg at teardown. Concurrency/file/process invariants can only be searched for
counterexamples, never proved: the labels in results/fs.json are NO_CEX_FOUND or COUNTEREXAMPLE.
"""

from __future__ import annotations

import contextlib
import os
import select
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

import cairnwork

SRC = str(Path(cairnwork.__file__).resolve().parent.parent)
_SPAWNED: list[subprocess.Popen] = []


@contextlib.contextmanager
def tmpdir():
    """A fresh real-path temp dir per Hypothesis example (the tmp_path fixture is shared)."""
    path = tempfile.mkdtemp(prefix="invfs-")
    try:
        yield Path(os.path.realpath(path))
    finally:
        for top, _dirs, _files in os.walk(path):  # tests may leave 0o500 dirs
            with contextlib.suppress(OSError):
                os.chmod(top, 0o700)
        shutil.rmtree(path, ignore_errors=True)


def kill_group(proc: subprocess.Popen) -> None:
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    with contextlib.suppress(subprocess.TimeoutExpired):
        proc.wait(timeout=5)


def spawn(
    code: str, *args: str, wait_ready: bool = True, timeout: float = 15.0
) -> subprocess.Popen:
    """Start ``python -S -c code args`` (cairnwork importable via sys.argv[0]-less SRC env).

    The child prints one line when ready; the parent reads it with a wall-clock timeout."""
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "INV_SRC": SRC}
    proc = subprocess.Popen(
        [
            sys.executable,
            "-S",
            "-c",
            "import os,sys;sys.path.insert(0, os.environ['INV_SRC']);" + code,
            *args,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=env,
        start_new_session=True,
    )
    _SPAWNED.append(proc)
    if wait_ready:
        ready, _, _ = select.select([proc.stdout], [], [], timeout)
        if not ready or not proc.stdout.readline():
            kill_group(proc)
            raise AssertionError("helper process did not become ready")
    return proc


def finish(proc: subprocess.Popen, timeout: float = 30.0) -> int:
    try:
        return proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_group(proc)
        raise AssertionError("helper process exceeded its wall-clock limit") from None


def group_gone(pgid: int, within: float = 3.0) -> bool:
    deadline = time.monotonic() + within
    while True:
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            return False
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.01)


@pytest.fixture(autouse=True)
def reap_children():
    yield
    while _SPAWNED:
        proc = _SPAWNED.pop()
        kill_group(proc)
        if proc.stdout:
            proc.stdout.close()

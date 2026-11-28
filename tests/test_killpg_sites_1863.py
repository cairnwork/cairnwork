"""#1863: every direct ``os.killpg`` on a child's pid goes through ``safe_kill.safe_killpg``.

A pgid of 0/1 or the caller's own group is never a child's group; a guarded site sends nothing.
"""

from __future__ import annotations

import ast
import os
import signal
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parent.parent
SITES = (
    "experimental/acceptance_casebook/replay_runner.py",
    "experimental/local_relay/process.py",
    "experimental/local_worker/agy_shim.py",
    "experimental/local_worker/tools.py",
    "scripts/env_smoke.py",
)


@pytest.mark.parametrize("rel", SITES)
def test_no_unguarded_killpg_call_remains(rel: str) -> None:
    tree = ast.parse((ROOT / rel).read_text())
    raw = [
        n.lineno
        for n in ast.walk(tree)
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "killpg"
    ]
    assert raw == []


def _refused_pgids() -> list[int]:
    return [0, 1, os.getpgrp()]


@pytest.mark.parametrize("pgid", _refused_pgids())
def test_local_worker_kill_group_refuses_foreign_pgid(
    pgid: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    from experimental.local_worker import tools

    sent: list[Any] = []
    monkeypatch.setattr(os, "killpg", lambda g, s: sent.append((g, s)))
    tools._kill_group(SimpleNamespace(pid=pgid))  # type: ignore[arg-type]
    assert sent == []


@pytest.mark.parametrize("pgid", _refused_pgids())
def test_agy_shim_timeout_refuses_foreign_pgid(pgid: int, monkeypatch: pytest.MonkeyPatch) -> None:
    from experimental.local_worker import agy_shim

    sent: list[Any] = []
    monkeypatch.setattr(os, "killpg", lambda g, s: sent.append((g, s)))

    class Child:
        pid = pgid

        def __init__(self) -> None:
            self.calls = 0

        def communicate(self, timeout: int | None = None) -> tuple[str, str]:
            self.calls += 1
            if self.calls == 1:
                raise subprocess.TimeoutExpired("x", 1)
            return "", ""

    assert agy_shim._collect_output(Child(), 100) is None  # type: ignore[arg-type]
    assert sent == []


def test_real_child_group_is_still_killed() -> None:
    from experimental.local_worker import tools

    proc = subprocess.Popen(["sleep", "30"], start_new_session=True)
    tools._kill_group(proc)
    assert proc.wait(timeout=10) == -signal.SIGKILL

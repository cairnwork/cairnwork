"""#1933 (Closes #1863): a site that ends its own child's process group signals that group only when
its id is above 1 and is not the caller's own. For 0, 1, a negative id or our own group it sends
nothing; for any other id, one SIGKILL goes to exactly that group (the positive control).

The sites are the local worker's tool invoker, the agy shim's timeout path and the env smoke's bare
test run (on a normal exit and on a timeout). ``os.killpg``, ``os.getpgrp`` and the child are
stand-ins, so no signal is ever sent."""

from __future__ import annotations

import os
import signal
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from experimental.local_worker import agy_shim, tools
from scripts import env_smoke


class _Child:
    """A started child that, if ``hangs``, outlives its first timed wait."""

    def __init__(self, pid: int, hangs: bool) -> None:
        self.pid, self.hangs, self.returncode = pid, hangs, 0

    def wait(self, timeout: float | None = None) -> int:
        if self.hangs and timeout is not None:
            raise subprocess.TimeoutExpired("child", timeout)
        return self.returncode

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        self.wait(timeout)
        return "", ""  # untimed, as after the kill, it returns at once


def _worker_tool(patch: pytest.MonkeyPatch, pid: int, hangs: bool) -> None:
    tools._kill_group(_Child(pid, hangs))  # pyright: ignore[reportArgumentType]


def _agy_timeout(patch: pytest.MonkeyPatch, pid: int, hangs: bool) -> None:
    child = _Child(pid, True)  # this site signals only on a timeout
    assert agy_shim._collect_output(child, 100) is None  # pyright: ignore[reportArgumentType]


def _env_smoke(patch: pytest.MonkeyPatch, pid: int, hangs: bool) -> None:
    child = _Child(pid, hangs)
    checkout = SimpleNamespace(path=Path("."))
    patch.setattr(env_smoke, "create_attempt_clone", lambda *a: checkout)
    patch.setattr(env_smoke, "remove_attempt_clone", lambda *a: None)
    patch.setattr(env_smoke.subprocess, "Popen", lambda *a, **k: child)
    probe = env_smoke.RepoProbe(Path("repo"), ("tests/test_a.py",), "/venv/bin/python")
    with tempfile.TemporaryDirectory() as raw:
        green = env_smoke._bare_is_green(probe, "HEAD", Path(raw), 5)
    assert green is (None if hangs else True)


_SITES: tuple[Callable[[pytest.MonkeyPatch, int, bool], None], ...] = (
    _worker_tool,
    _agy_timeout,
    _env_smoke,
)


@given(
    pid=st.one_of(st.integers(min_value=-3, max_value=3), st.integers(-70000, 70000)),
    own=st.integers(min_value=2, max_value=70000),
    ours=st.booleans(),
    hangs=st.booleans(),
)
@example(pid=0, own=500, ours=False, hangs=True)  # our own group, spelled 0
@example(pid=1, own=500, ours=False, hangs=False)  # the last refused id
@example(pid=-7, own=500, ours=False, hangs=True)
@example(pid=9, own=500, ours=True, hangs=False)  # our own group, spelled by its id
@example(pid=2, own=500, ours=False, hangs=True)  # control: the first id that is signalled
def test_a_child_kill_site_never_signals_a_protected_group(
    pid: int, own: int, ours: bool, hangs: bool
) -> None:
    pid = own if ours else pid
    want = [(pid, signal.SIGKILL)] if pid > 1 and pid != own else []
    for site in _SITES:
        sent: list[tuple[int, int]] = []
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(os, "getpgrp", lambda: own)
            patch.setattr(os, "killpg", lambda group, sig, sent=sent: sent.append((group, sig)))
            site(patch, pid, hangs)
        assert sent == want, site.__name__

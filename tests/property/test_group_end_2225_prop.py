"""#2225 as a property over the three places that end a run's process group. On macOS one group
signal can miss a member, so the signal is repeated until the group is gone: a confined run, a
helper child and an agy stop each leave no member behind, however many signals it takes (up to the
limit). A member that outlasts the five-second limit is signalled for that long, and then the
confined run counts one survivor and the agy sweep is not gone."""

from __future__ import annotations

import io
import signal
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import child_run, confined, safe_kill
from cairnwork.workers import agy

PID = 999_999_999  # never a real process: every group signal goes to the fake
SIGNALS = st.one_of(st.integers(1, 40), st.none())  # signals the last member takes; None: never


class Group:
    """A process group whose last member dies at signal number ``needs``. While it lives, a
    signal after the first is accepted or, if ``denies``, answered with PermissionError."""

    def __init__(self, needs: int | None, denies: bool) -> None:
        self.needs, self.denies = needs, denies
        self.sent, self.alive, self.now = 0, True, 0.0

    def killpg(self, group: int, sig: int) -> None:
        assert (group, sig) == (PID, signal.SIGKILL)
        if not self.alive:
            raise ProcessLookupError
        self.sent += 1
        if self.sent == self.needs:
            self.alive = False
        elif self.denies and self.sent > 1:
            raise PermissionError

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def _process() -> Any:
    return SimpleNamespace(
        pid=PID,
        returncode=0,
        stdin=io.BytesIO(),
        stdout=io.BytesIO(),
        wait=lambda timeout=None: 0,
    )


def _patch(patch: pytest.MonkeyPatch, group: Group) -> None:
    clock = SimpleNamespace(monotonic=lambda: group.now, sleep=group.sleep)
    patch.setattr(safe_kill.os, "killpg", group.killpg)  # the one ``os`` all three callers use
    # raising=False: before the fix safe_kill imports neither, and the callers signal once or twice
    patch.setattr(safe_kill, "time", clock, raising=False)
    patch.setattr(safe_kill, "sys", SimpleNamespace(platform="darwin"), raising=False)


def _check_end(group: Group, where: str) -> None:
    if group.needs is None:
        assert group.alive and group.now >= 5.0, f"{where}: gave up after {group.now}s"
    else:
        assert not group.alive, f"{where}: a member survived {group.sent} of {group.needs} signals"


@given(SIGNALS, st.booleans())
@example(4, False)  # missed signals: repeated until gone
@example(None, True)  # never gone: reported
def test_a_confined_run_is_clean_only_when_its_group_is_gone(needs, denies):
    group = Group(needs, denies)
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        _patch(patch, group)
        patch.setattr(confined.subprocess, "Popen", lambda *_a, **_k: _process())
        patch.setattr(confined, "_wait_unreaped", lambda *_a: True)
        namespaces = SimpleNamespace(hold_inits=lambda _pid: [], await_exit=lambda _inits: None)
        patch.setattr(confined, "proc_ns", namespaces, raising=False)  # newer than the fix
        none = confined.survivor_argv.Survivors(0)
        patch.setattr(confined, "_sweep_survivors", lambda *_a: none)

        env = {confined.RUN_TOKEN_VAR: "t"}
        survivors = confined.execute(["x"], None, env, 30, Path(tmp) / "log")[2]

    _check_end(group, "confined")
    expected = (1, ("group still running",)) if needs is None else (0, ())
    assert (int(survivors), survivors.reasons) == expected


@given(SIGNALS, st.booleans())
@example(4, False)
@example(None, False)
def test_a_helper_child_leaves_no_member_behind(needs, denies):
    group = Group(needs, denies)
    with pytest.MonkeyPatch.context() as patch:
        _patch(patch, group)
        patch.setattr(child_run.subprocess, "Popen", lambda *_a, **_k: _process())

        child_run.run_child(["x"], b"", timeout=30, output_cap=100)

    _check_end(group, "child_run")


@given(SIGNALS, st.booleans())
@example(4, True)
@example(None, False)
def test_an_agy_stop_is_gone_only_when_its_group_is_gone(needs, denies):
    group = Group(needs, denies)
    with pytest.MonkeyPatch.context() as patch:
        _patch(patch, group)
        patch.setattr(agy, "sweep_marked", lambda *_a, **_k: confined.Sweep(listed=True))
        patch.setattr(agy, "confirm_gone", lambda first, _look: first)

        swept = agy._stop(_process(), None, "a")[1]

    _check_end(group, "agy")
    assert swept.gone is (needs is not None)

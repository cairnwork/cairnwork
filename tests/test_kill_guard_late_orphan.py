"""A SIGKILLed driver's late-born grandchild and the kill guard (#1939).

A recovery sweep signals orphans of the driver a drill killed, including one born after the
kill, which the guard never saw below the test. It knows such a process only by the group the
driver leads; a driver in the test's own group gives it nothing, and the guard refuses.
"""

import os
import signal
import subprocess
import sys
import time
from contextlib import suppress
from pathlib import Path

import pytest
import test_recovery_leftovers as drill
from kill_guard import REAL_KILL, Guard, KillGuardError

# Both levels end by themselves (bounded loops and sleeps) even if the test is interrupted.
CHILD = """
import pathlib, subprocess, sys, time
work = pathlib.Path(sys.argv[1])
(work / "child").write_text("up")
for _ in range(1200):
    if (work / "go").exists():
        late = subprocess.Popen(["/bin/sleep", "30"])
        (work / "late.tmp").write_text(str(late.pid))
        (work / "late.tmp").rename(work / "late")
        late.wait()
        break
    time.sleep(0.05)
"""
DRIVER = """
import subprocess, sys, time
subprocess.Popen([sys.executable, "-c", sys.argv[1], sys.argv[2]])
time.sleep(30)
"""


def _wait_for(path: Path) -> str:
    deadline = time.monotonic() + 30
    while not path.exists():
        assert time.monotonic() < deadline, f"{path.name} never appeared"
        time.sleep(0.05)
    return path.read_text()


@pytest.mark.parametrize("new_session", [True, False], ids=["own-group", "test-group"])
def test_a_grandchild_born_after_the_driver_is_killed(tmp_path, new_session):
    guard = Guard(REAL_KILL, None)  # a guard of its own: it learns only what this test does
    driver = subprocess.Popen(
        [sys.executable, "-c", DRIVER, CHILD, str(tmp_path)], start_new_session=new_session
    )
    guard.started.append(driver)
    late = None
    try:
        _wait_for(tmp_path / "child")
        guard.kill(driver.pid, signal.SIGKILL)
        driver.wait(timeout=30)
        (tmp_path / "go").touch()
        late = int(_wait_for(tmp_path / "late"))
        if new_session:
            guard.kill(late, signal.SIGKILL)
            late = None  # killed: the number is no longer ours to signal
        else:
            with pytest.raises(KillGuardError, match="not its own"):
                guard.kill(late, signal.SIGKILL)
    finally:
        if driver.poll() is None:
            driver.kill()
            driver.wait(timeout=30)
        if late is not None:
            with suppress(ProcessLookupError):
                REAL_KILL(late, signal.SIGKILL)  # this test's own orphan, pid from its own file


def test_the_p2p_drill_driver_leads_its_own_group(tmp_path, monkeypatch):
    stand_in = tmp_path / "driver.py"
    stand_in.write_text("import time\ntime.sleep(30)\n")
    monkeypatch.setattr(drill, "DRIVER", stand_in)  # the real _driver, with a harmless script
    proc = drill._driver((tmp_path, "base", "tests"), tmp_path, "n")
    try:
        assert os.getpgid(proc.pid) == proc.pid
    finally:
        proc.kill()
        proc.wait(timeout=30)

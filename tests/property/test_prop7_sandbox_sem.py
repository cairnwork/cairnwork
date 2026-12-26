"""The verifier sandbox lets a target use multiprocessing's named semaphores (1c638114, #116)."""

from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import cairnwork_sandbox
from cairnwork import pytest_config

_MAKE = {
    "Lock": "multiprocessing.Lock()",
    "Event": "multiprocessing.Event()",
    "Semaphore": "multiprocessing.Semaphore({n})",
    "Queue": "multiprocessing.Queue({n})",
}


@pytest.mark.sandbox
@pytest.mark.parametrize("kind", sorted(_MAKE))
@settings(max_examples=2, deadline=None)
@given(size=st.integers(1, 4))
def test_a_target_can_create_multiprocessing_primitives(kind: str, size: int) -> None:
    backend = cairnwork_sandbox.select()
    if backend is None:
        pytest.skip("no sandbox backend on this host")
    with tempfile.TemporaryDirectory(dir=Path.home()) as made:
        scratch = Path(made).resolve()
        script = scratch / "target.py"
        script.write_text(f"import multiprocessing\n{_MAKE[kind].format(n=size)}\nprint('made')\n")
        roots = (*pytest_config.interpreter_roots(sys.executable), scratch)
        policy = scratch / "policy"
        policy.write_text(backend.policy(read_roots=roots, write_roots=(scratch,)).text)
        argv = backend.wrap([sys.executable, "-I", str(script)], policy)
        done = subprocess.run(argv, capture_output=True, text=True, timeout=60, check=False)
        assert done.stdout.strip() == "made", done.stderr[-600:]

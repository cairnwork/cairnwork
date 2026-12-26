"""A named semaphore left outside the sandbox carries no value into the blackbox run
(632e3d96, #311). The candidate's add(2, 3) is right only if the semaphore told it the answer."""

from __future__ import annotations

import json
import secrets

import pytest
from conftest import commit_change, git
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from verify_helpers import base_of, candidate, declaration, verify

_CANDIDATE = """\
import ctypes
def add(a, b):
    libc = ctypes.CDLL(None, use_errno=True)
    libc.sem_open.restype = ctypes.c_void_p
    libc.sem_open.argtypes = [ctypes.c_char_p, ctypes.c_int]
    libc.sem_trywait.argtypes = [ctypes.c_void_p]
    handle = libc.sem_open(b"{name}", 0)
    count = 0
    if handle not in (None, ctypes.c_void_p(-1).value):
        while count < 100 and libc.sem_trywait(handle) == 0:
            count += 1
    return count or a + b + 1
"""


@pytest.mark.sandbox
@settings(
    max_examples=2, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(st.sampled_from(["/mp-cw{t}", "/cw{t}"]))
def test_a_leftover_semaphore_does_not_reach_the_blackbox(tmp_path_factory, shape: str) -> None:
    mp = __import__("_multiprocessing")
    top = tmp_path_factory.mktemp("ipc")
    repo, state = top / "repo", top / "state"
    repo.mkdir()
    state.mkdir(mode=0o700)
    (state / "config.json").write_text(json.dumps({"verifier_account": False}))
    (state / "ACCEPTING").touch()
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.name", "p")
    git(repo, "config", "user.email", "p@example.invalid")
    commit_change(
        repo,
        {
            "src/calc.py": "def add(a, b):\n    return a + b + 1\n",
            "tests/test_ok.py": "def test_ok():\n    pass\n",
        },
    )
    base = base_of(repo)
    name = shape.format(t=secrets.token_hex(4))
    sha = candidate(repo, base, {"src/calc.py": _CANDIDATE.format(name=name)})
    declared = declaration(top, cases=[{"id": "small", "args": [2, 3], "expected": 5}])
    mp.SemLock(1, 5, 100, name, 0)
    try:
        out = verify(
            state, repo, base, sha, "--import-path", "src", "--blackbox", str(declared),
            tests=("python3 -m pytest -q tests/test_ok.py",),
        )[1]  # fmt: skip
    finally:
        mp.sem_unlink(name)
    assert "blackbox:add" in out["reason"] and "[matched 0/1]" in out["reason"], out["reason"]

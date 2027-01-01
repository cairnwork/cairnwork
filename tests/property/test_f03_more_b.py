"""Second half of test_f03_more.py (split to stay under the 400-line size cap)."""

from __future__ import annotations

import importlib
import ipaddress
import json
import os
import socket
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

_QUICK = settings(
    max_examples=25, deadline=None, database=None, phases=(Phase.explicit, Phase.generate)
)


def _parent() -> bool:
    return os.environ.get("PROP_PARENT_MODE") == "1"


def _need(name: str) -> Any:
    """Import a target lazily; only the target module itself may be absent in a parent."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name and _parent():
            pytest.skip(f"target module unavailable in parent snapshot: {name}")
        raise


# --- 2184149495 -----------------------------------------------------------------------------
@settings(max_examples=12, deadline=None, database=None, phases=(Phase.explicit, Phase.generate))
@given(
    st.sampled_from(["popen", "boot_mark", "fdopen"]),
    st.sampled_from([OSError, MemoryError, ValueError]),
)
def test_agy_run_leaves_no_log_descriptor_open_when_launch_steps_fail(
    where: str, kind: type
) -> None:
    agy = _need("cairnwork.workers.agy")
    with tempfile.TemporaryDirectory(prefix="f03-agy-") as tmp:
        root = Path(tmp)
        binary = root / "agy"
        binary.write_text(f"#!{sys.executable}\npass\n")
        binary.chmod(0o755)
        workdir = root / "attempt-f03"
        workdir.mkdir()
        fds: list[int] = []
        real_open = os.open

        def capture(*args: Any, **kwargs: Any) -> int:
            fd = real_open(*args, **kwargs)
            fds.append(fd)
            return fd

        def boom(*_a: Any, **_k: Any) -> Any:
            raise kind("injected")

        patches = [patch.object(agy.os, "open", capture)]
        if where == "popen":
            patches.append(patch.object(agy.subprocess, "Popen", boom))
        elif where == "boot_mark":
            patches.append(patch.object(agy.proc_start, "boot_mark", boom))
        else:
            patches.append(patch.object(agy.os, "fdopen", boom))
        task = SimpleNamespace(title="t", instructions="i", allowed_files=("a.py",))
        for p in patches:
            p.start()
        try:
            with pytest.raises(kind):
                agy.AgyWorker(agy=str(binary)).run(workdir, task)
        finally:
            for p in reversed(patches):
                p.stop()
        open_fds = []
        for fd in fds:
            try:
                os.fstat(fd)
                open_fds.append(fd)
            except OSError:
                pass
        for fd in open_fds:
            os.close(fd)
        assert fds, "the worker opened no log descriptor"
        assert not open_fds, f"log descriptor left open after a failed {where}"


# --- 8c9901911a -----------------------------------------------------------------------------
@settings(_QUICK)
@given(
    st.one_of(
        st.integers(10**6, 10**12), st.floats(min_value=1e6, max_value=1e300), st.just(10**400)
    )
)
def test_ingress_refuses_a_timeout_far_past_any_cap(timeout: Any) -> None:
    ingress = _need("cairnwork_protocol.ingress")
    try:
        server = ingress.serve("127.0.0.1", 0, "token", {}, timeout=timeout)
    except ingress.IngressError as exc:
        assert exc.code == "INGRESS_TIMEOUT_INVALID"
        return
    server.server_close()
    raise AssertionError("a timeout of hours or more must be refused")


@settings(_QUICK)
@given(st.floats(min_value=0.5, max_value=60.0))
def test_ingress_accepts_an_ordinary_timeout(timeout: float) -> None:
    ingress = _need("cairnwork_protocol.ingress")
    ingress.serve("127.0.0.1", 0, "token", {}, timeout=timeout).server_close()


@settings(_QUICK)
@given(
    st.lists(st.ip_addresses(v=4), min_size=1, max_size=3).filter(
        lambda ips: any(not ipaddress.ip_address(str(i)).is_loopback for i in ips)
    ),
)
def test_localhost_resolving_off_loopback_is_not_a_loopback_bind(ips: list[Any]) -> None:
    ingress = _need("cairnwork_protocol.ingress")
    rows = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (str(ip), 0)) for ip in ips]
    with patch.object(ingress.socket, "getaddrinfo", lambda *_a, **_k: rows):
        with pytest.raises(ingress.IngressError) as caught:
            ingress.check_bind("localhost", 8080)
    assert caught.value.code == "INGRESS_BIND_NOT_LOOPBACK"


# --- 90f79a833a -----------------------------------------------------------------------------
@settings(max_examples=25, deadline=None, database=None, phases=(Phase.explicit, Phase.generate))
@given(
    st.text(alphabet="abcdefgh0123", min_size=1, max_size=12),
    st.text(alphabet="abcdef0123", min_size=8, max_size=16),
)
def test_cancel_and_recovery_leave_another_owners_task_bound(key: str, card: str) -> None:
    intake_mod = _need("cairnwork.intake")
    recovery = _need("cairnwork.recovery")
    with tempfile.TemporaryDirectory(prefix="f03-own-") as tmp:
        with patch.object(intake_mod, "_spawn", lambda *_a, **_k: SimpleNamespace()):
            intake = intake_mod.Intake(Path(tmp) / "state")
            intake.set_accepting(True)
            task = intake.ledger.bind(key, {"a": 1}, "nexus-new", card).record.task_id
            with pytest.raises(intake_mod.IntakeRefused) as caught:
                intake.cancel(task)
            assert "OWNER_MISMATCH" in str(caught.value) + str(getattr(caught.value, "code", ""))
            assert intake.status(task_id=task)["status"] == "BOUND"
            recovery.recover(
                ledger=intake.ledger,
                notary=intake.notary,
                journal=intake.journal,
                run_root=intake.run_root,
            )
            assert intake.status(task_id=task)["status"] == "BOUND"


# --- c15c98f5a2 -----------------------------------------------------------------------------
@settings(_QUICK)
@given(st.integers(min_value=1, max_value=40))
def test_a_report_one_byte_over_the_cap_is_too_big_and_one_at_the_cap_is_read(n: int) -> None:
    guard = _need("cairnwork.report_guard")
    nonce = "n0nce"
    ids = [f"t.py::test_{i}" for i in range(n)]
    raw = json.dumps({"nonce": nonce, "collected": ids, "outcomes": dict.fromkeys(ids, "passed")})
    with tempfile.TemporaryDirectory(prefix="f03-guard-") as tmp:
        path = Path(tmp) / "verdict.json"
        path.write_text(raw)
        with patch.object(guard, "MAX_REPORT_BYTES", len(raw)):
            at_cap = guard.read_verdict(path, nonce)
        with patch.object(guard, "MAX_REPORT_BYTES", len(raw) - 1):
            over = guard.read_verdict(path, nonce)
    assert not getattr(at_cap, "too_big", False), "a report exactly at the cap is within it"
    assert not over.ran and over.outcomes == {}
    assert getattr(over, "too_big", False) is True, "the caller cannot tell why nothing was read"

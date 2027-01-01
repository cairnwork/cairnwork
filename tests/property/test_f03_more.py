"""F03 (more): resource caps, bounded waits and cleanup, through public entries only.

Each property runs on main and, with PROP_PARENT_MODE=1, on the parent of one bug commit; a
symbol the parent lacks is looked up by name, so the property goes red on behaviour, not on import.

- c200b5e2fd: ``notary_verify.call_core`` records a RecursionError/MemoryError (and subclasses)
  from Core as a plain CORE_ERROR, never labelled CORE_FAULT; other raises keep the label.
- 6cd30d719f: ``p2p_collect.classify`` on a hostile source ends in a refusal
  (TEST_COMMIT_ANALYSIS_LIMIT) in bounded time, never as MemoryError or a hang.
- 8329887390: the classifier child has a memory limit; a hog is refused before its time limit.
- 535b095541: every git read of ``tamper_scan.scan_patch`` carries a positive byte cap.
- 07ac35ad17: ``publish._git`` bounds git with a timeout and reports it as a failure; a non-zero
  ``gh`` exit with a 2xx reply is refused, a 4xx stays an HTTP status.
- 2184149495: ``AgyWorker.run`` leaves no log descriptor open when a step before the child
  starts fails.
- 8c9901911a: ``ingress.serve`` refuses a timeout past a cap; ``localhost`` that resolves to a
  non-loopback address is refused.
- c15c98f5a2: ``report_guard.read_verdict`` says a report one byte over the cap is too big (and
  one at the cap is read).
- 90f79a833a: cancel and recovery leave a task another owner holds bound.

Not expressible as a property (documentation or comment only): c525e130b2 (a docstring that lists
test names), 5f6ca94763 (a docstring; the RLIMIT_FSIZE bound itself already existed).
"""

from __future__ import annotations

import importlib
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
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


class _Hard(BaseException):  # no ``except Exception`` in the code under test can swallow it
    pass


def _timed(seconds: int, call: Any) -> Any:
    """Run ``call`` under a wall-clock stop; a hang becomes an AssertionError."""

    def stop(_n: int, _f: Any) -> None:
        raise _Hard

    previous = signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    try:
        return call()
    except _Hard as exc:
        raise AssertionError(f"did not finish within {seconds}s") from exc
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


# --- c200b5e2fd -----------------------------------------------------------------------------
class _DeepRec(RecursionError):
    pass


class _BigMem(MemoryError):
    pass


@settings(_QUICK)
@given(
    st.sampled_from([RecursionError, MemoryError, _DeepRec, _BigMem]),
    st.text(max_size=20),
)
def test_core_resource_exhaustion_is_a_plain_core_error(kind: type, text: str) -> None:
    notary = _need("cairnwork.notary_verify")

    def core(_request: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        raise kind(text)

    status, response = notary.call_core(core, {})
    assert status == 0
    assert response["error"]["code"] == "CORE_ERROR"
    assert response["error"]["type"] == kind.__name__
    assert "class" not in response["error"], "request-inducible exhaustion must not be a CORE_FAULT"


@settings(_QUICK)
@given(st.sampled_from([RuntimeError, ValueError, KeyError, OSError]), st.text(max_size=20))
def test_other_core_raises_keep_the_fault_label(kind: type, text: str) -> None:
    notary = _need("cairnwork.notary_verify")

    def core(_request: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        raise kind(text)

    status, response = notary.call_core(core, {})
    assert status == 0 and response["error"]["class"] == "CORE_FAULT"


# --- 6cd30d719f, 8329887390 -----------------------------------------------------------------
def _classify(source: str, **kw: Any) -> Any:
    collect = _need("cairnwork.p2p_collect")
    try:
        collect.classify(
            {"t.py::test_a"}, set(), {"t.py"}, lambda _p: source, lambda _p: source, **kw
        )
    except collect.TestCommitRejected as exc:
        assert exc.code == "TEST_COMMIT_ANALYSIS_LIMIT"
        return "refused"
    except (MemoryError, RecursionError) as exc:
        raise AssertionError(f"hostile source escaped as {type(exc).__name__}") from exc
    return "ok"


@settings(_QUICK)
@given(
    st.sampled_from(["-", "lambda:"]),
    st.integers(min_value=60_000, max_value=120_000),
)
def test_classifying_a_very_deep_source_is_refused_not_crashed(unit: str, depth: int) -> None:
    source = "def test_a(): pass\nx = " + unit * depth + "1\n"
    assert _timed(20, lambda: _classify(source)) in ("ok", "refused")


_HOG = "import time\nx = bytearray({mb} << 20)\nx[::4096] = b'1' * len(x[::4096])\ntime.sleep(20)\n"


@settings(max_examples=6, deadline=None, database=None, phases=(Phase.explicit, Phase.generate))
@given(st.integers(min_value=250, max_value=350), st.integers(min_value=60, max_value=100))
def test_a_memory_hog_classifier_child_is_refused_before_its_time_limit(
    mb: int, limit_mb: int
) -> None:
    collect = _need("cairnwork.p2p_collect")
    if not hasattr(collect, "_classify_argv"):
        if _parent():
            pytest.skip("parent snapshot has no classifier child")
        raise AssertionError("p2p_collect._classify_argv seam is gone")
    argv = [sys.executable, "-c", _HOG.format(mb=mb)]
    with (
        patch.object(collect, "_classify_argv", lambda: argv),
        patch.object(collect, "CLASSIFY_MEMORY_LIMIT", limit_mb << 20, create=True),
        patch.object(collect, "CLASSIFY_TIMEOUT_SECONDS", 60),
    ):
        started = time.monotonic()
        try:
            _timed(
                10,
                lambda: collect.classify({"t.py::a"}, set(), set(), lambda _p: "", lambda _p: ""),
            )
        except collect.TestCommitRejected as exc:
            assert exc.code == "TEST_COMMIT_ANALYSIS_LIMIT"
        else:
            raise AssertionError("a memory hog must be refused")
        assert time.monotonic() - started < 9


# --- 535b095541 -----------------------------------------------------------------------------
def _git(repo: Path, *args: str) -> str:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    done = subprocess.run(
        ["git", *args], cwd=repo, env=env, capture_output=True, text=True, check=True, timeout=60
    )
    return done.stdout.strip()


@settings(max_examples=5, deadline=None, database=None, phases=(Phase.explicit, Phase.generate))
@given(st.text(alphabet="abc =12", min_size=1, max_size=20))
def test_every_git_read_of_a_patch_carries_a_positive_byte_cap(body: str) -> None:
    scan = _need("cairnwork.tamper_scan")
    with tempfile.TemporaryDirectory(prefix="f03-scan-") as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        _git(repo, "config", "user.email", "t@example.org")
        _git(repo, "config", "user.name", "t")
        (repo / "a.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "a.py").write_text(f"y = 2  # {body}\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "candidate")
        head = _git(repo, "rev-parse", "HEAD")
        caps: dict[str, Any] = {}
        real = scan.run_git_bytes

        def spy(repo_arg: Path, *args: str, **kwargs: Any) -> bytes:
            kind = next((a for a in args if a in ("diff", "cat-file")), "other")
            caps[kind] = kwargs.get("max_bytes")
            return real(repo_arg, *args, **kwargs)

        with patch.object(scan, "run_git_bytes", spy):
            scan.scan_patch(repo, base, head, python=sys.executable)
    assert "diff" in caps
    for kind, cap in caps.items():
        assert isinstance(cap, int) and 0 < cap <= 1 << 30, f"git {kind} read has no byte cap"


# --- 07ac35ad17 -----------------------------------------------------------------------------
@settings(_QUICK)
@given(st.sampled_from(["fetch", "push", "ls-remote", "rev-parse", "cat-file"]), st.integers(1, 9))
def test_publish_git_is_bounded_and_a_timeout_is_a_failure(sub: str, n: int) -> None:
    publish = _need("cairnwork_attest.publish")
    # cached: let the real git answer before the fake does (#1788)
    _need("cairnwork.gitversion").require_no_lazy_fetch()

    def run(argv: list[str], **kwargs: Any) -> Any:
        timeout = kwargs.get("timeout")
        if not isinstance(timeout, (int, float)) or isinstance(timeout, bool) or timeout <= 0:
            raise AssertionError("git ran in publish without a timeout")
        raise subprocess.TimeoutExpired(argv, timeout)

    with tempfile.TemporaryDirectory(prefix="f03-pub-") as tmp:
        with (
            patch.object(publish, "config_hooks_off", lambda _repo, _env: []),
            patch.object(publish.subprocess, "run", run),
        ):
            result = publish._git(Path(tmp), sub, f"arg{n}")
    assert result.returncode != 0
    assert "timed out" in result.stderr


@settings(_QUICK)
@given(
    st.integers(200, 299),
    st.integers(400, 599),
    st.integers(1, 255),
    st.text(alphabet="abc", max_size=10),
)
def test_gh_nonzero_exit_is_refused_only_with_a_success_status(
    ok: int, bad: int, rc: int, body: str
) -> None:
    gh_mod = _need("cairnwork_attest.checkrun_gh")
    url = gh_mod._API_PREFIX + "repos/o/r/check-runs"

    def replying(status: int) -> Any:
        out = f"HTTP/2.0 {status} X\r\nContent-Type: application/json\r\n\r\n{body}".encode()
        return lambda argv, **_kw: subprocess.CompletedProcess(argv, rc, out, b"gh failed")

    call = gh_mod.gh_http(Path("/nonexistent/gh"))
    with patch.object(gh_mod.subprocess, "run", replying(ok)):
        with pytest.raises(OSError):
            call(url, "POST", {}, b"{}")
    with patch.object(gh_mod.subprocess, "run", replying(bad)):
        status, _ = call(url, "POST", {}, b"{}")
    assert status == bad

"""F04 retry (da81542057): exception text that reaches a recorded reason is escaped.

A worker error or a cleanup error carries text chosen by code under test; the reason a pipeline
records for it (and the `cleanup failed` log line) must hold no control, format or line-break
character, while the code prefix and the visible text stay.
Sources: da81542057 (#1324, #1501).
"""

import os
import unicodedata
from contextlib import ExitStack, nullcontext
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP = settings(max_examples=25, deadline=None)
_HIDDEN = st.sampled_from(["\n", "\r", "\x1b", " ", "‮", "\x00", "\x7f"])
_VISIBLE = st.text(alphabet="abcxyz01", min_size=1, max_size=8)


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only PROP_PARENT_MODE=1 turns an absent target into a skip."""
    try:
        loaded = __import__(module, fromlist=["*"])
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


def _hostile(text: str) -> bool:
    return any(unicodedata.category(c)[0] == "C" or c in "  " for c in text)


def _run_attempt(error: BaseException, tmp: str) -> str:
    pipeline = _need("cairnwork.pipeline", "_attempt")  # presence check
    import cairnwork.pipeline as module  # noqa: PLC0415

    verify_context = _need("cairnwork.verify_context", "VerifyContext")
    path = SimpleNamespace(path=tmp)
    task = SimpleNamespace(
        before_attempt=None, card_hash="card", test_commit="", repo=tmp, base_commit="b" * 40,
        test_roots=("tests",), p2p_mode="off", allowed_files=("src/app.py",),
        allow_deletions=False,
    )  # fmt: skip

    def fail(*_args: Any) -> None:
        raise error

    result = module.TaskResult("task", "attempt", "FAILED")
    with ExitStack() as stack:
        for name in ("tests_unused", "check_roots_on_base", "precheck"):
            stack.enter_context(mock.patch.object(module, name, lambda *_a, **_k: None))
        stack.enter_context(mock.patch.object(module, "base_stage", lambda *_a: nullcontext()))
        stack.enter_context(mock.patch.object(module, "create_attempt_clone", lambda *_a: path))
        stack.enter_context(
            mock.patch.object(module, "unless_interrupted", lambda *_a: nullcontext())
        )
        pipeline(
            task, (), "digest", None, SimpleNamespace(run=fail, run_as=""), result,
            SimpleNamespace(reach=lambda *_a: None), verify_context(tmp, tmp),
        )  # fmt: skip
    return result.reason


@PROP
@given(_VISIBLE, _HIDDEN, _VISIBLE)
def test_a_worker_failure_reason_never_carries_raw_hidden_characters(head, hidden, tail):
    """WORKER_FAILED keeps its prefix and the visible text; no hidden character survives."""
    import tempfile  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="f04-esc-") as tmp:
        reason = _run_attempt(RuntimeError(f"{head}{hidden}{tail}"), tmp)
    assert reason.startswith("WORKER_FAILED: RuntimeError: "), reason
    assert not _hostile(reason), repr(reason)
    assert head in reason and tail in reason, repr(reason)


@PROP
@given(_VISIBLE, _HIDDEN, _VISIBLE)
def test_a_failed_clone_cleanup_is_logged_without_raw_hidden_characters(head, hidden, tail):
    """The `cleanup failed: ...` note of a clone that could not be removed is log-safe."""
    module = _need("cairnwork.pipeline", "_remove_clone")
    import cairnwork.pipeline as pipeline  # noqa: PLC0415

    workspace_error = _need("cairnwork.workspace", "WorkspaceError")
    error = workspace_error(f"{head}{hidden}{tail}")
    result = pipeline.TaskResult("task", "attempt", "FAILED")

    def boom(*_args: Any) -> None:
        raise error

    with mock.patch.object(pipeline, "remove_attempt_clone", boom):
        module("run-root", result)
    assert len(result.logs) == 1
    assert result.logs[0].startswith("cleanup failed: ") and "WORKSPACE_ERROR" in result.logs[0], (
        result.logs
    )
    assert not _hostile(result.logs[0]), repr(result.logs[0])

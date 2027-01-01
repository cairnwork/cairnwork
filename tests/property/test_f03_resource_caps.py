"""F03: resource caps, recursion depth, and timeouts.

Family rule: an input beyond a size, depth, or count cap is refused explicitly or reported with
an error category; it neither hangs nor crashes, and cap-1 and cap+1 do not get the same outcome.

Parent-mode results (M1, PROP_PARENT_MODE=1, each commit's parent): red on 8 of 19 members.
- d05b4c4c65, ab7ff4dab9, 69f26d7eb2, 6757cc7f03: one huge added line is refused within a time
  budget (``tamper_scan.scan_added_lines``; the older scanner is quadratic on long lines).
- 7efa3df790, 85014480a9, 9b5a7be518, 6b0c5890af: a deeply nested statement is a shape refusal,
  not a RecursionError (``publish.publish_bundle``).

Not covered (INEXPRESSIBLE through a small, fast black-box property), 9 members: Core error
label (c200b5e2fd), child-process memory and FSIZE limits (8329887390, 5f6ca94763), P2P
classifier child timeout (6cd30d719f), tamper-scan bytecode pins (c525e130b2), ingress draining
(8c9901911a), git read cap (535b095541), bounded git in publish (07ac35ad17), agy log closing
(2184149495). UNPORTABLE, 2 members: c15c98f5a2 (module absent in parent) and 90f79a833a
(unrelated to this rule; its parent lacks the imported ``cairnwork.present``).
"""

from __future__ import annotations

import base64
import importlib
import json
import os
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from types import FrameType
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

_QUICK = settings(
    deadline=None,
    database=None,
    phases=(Phase.explicit, Phase.generate),
    report_multiple_bugs=False,
)
_BIG_LINE = 131_072
_TIME_BUDGET_SECONDS = 4.0
_HARD_STOP_SECONDS = 6


def _need(name: str) -> Any:
    """Import a target lazily; only the target module itself may be absent in a parent."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"target module unavailable in parent snapshot: {name}")
        raise


class _HardStop(BaseException):  # no ``except Exception`` in the scanner can swallow it
    pass


def _alarm(_signum: int, _frame: FrameType | None) -> None:
    raise _HardStop("scan did not finish within the hard stop")


def _timed(call: Any) -> tuple[Any, float]:
    """Run ``call`` under a hard wall-clock stop so a quadratic parent cannot hang the run."""
    previous = signal.signal(signal.SIGALRM, _alarm)
    signal.alarm(_HARD_STOP_SECONDS)
    started = time.monotonic()
    try:
        value = call()
    except _HardStop as exc:
        raise AssertionError(str(exc)) from exc
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)
    return value, time.monotonic() - started


_UNITS = [
    "CAIRNWORK_ environ ",
    "from os import ",
    "import _pytest.",
    "del a.",
    "a.",
    "(",
    "x",
    " sys . modules ",
    "gc.get_objects() ",
]


@settings(_QUICK, max_examples=12)
@given(
    st.sampled_from(_UNITS),
    st.integers(min_value=_BIG_LINE, max_value=2 * _BIG_LINE),
)
def test_one_huge_added_line_is_refused_in_bounded_time(unit: str, size: int) -> None:
    """A hostile line far past any sane cap is reported as a finding, and quickly."""
    scanner = _need("cairnwork.tamper_scan")
    line = (unit * (size // len(unit) + 1))[:size]
    findings, elapsed = _timed(lambda: scanner.scan_added_lines("src/generated.py", [(3, line)]))
    assert elapsed < _TIME_BUDGET_SECONDS
    assert findings, "an over-long added line must not pass unreported"


@settings(_QUICK, max_examples=12)
@given(
    st.sampled_from(_UNITS),
    st.integers(min_value=1, max_value=64),
    st.integers(min_value=0, max_value=4),
)
def test_short_lines_next_to_a_huge_line_are_still_read(
    unit: str, repeat: int, position: int
) -> None:
    """One over-long line does not hide a forbidden construct on another added line."""
    scanner = _need("cairnwork.tamper_scan")
    huge = "x" * _BIG_LINE
    bad = "import os; os._exit(0)  # " + unit * repeat
    lines = [(n + 1, "y = 1") for n in range(4)]
    lines.insert(position, (position + 1, huge))
    lines.append((99, bad))
    findings, elapsed = _timed(lambda: scanner.scan_added_lines("src/generated.py", lines))
    assert elapsed < _TIME_BUDGET_SECONDS
    assert any(finding.line == 99 for finding in findings)


@settings(_QUICK, max_examples=10)
@given(depth=st.integers(min_value=150_000, max_value=250_000))
def test_publish_of_a_too_deep_statement_is_a_shape_refusal(depth: int) -> None:
    """A statement nested past the recursion limit is refused with a code, not a traceback."""
    publish = _need("cairnwork_attest.publish")
    nested = b"[" * depth + b"0" + b"]" * depth
    envelope = {"payload": base64.b64encode(nested).decode("ascii")}

    def git(_repo: Path, *_args: str, **_kw: Any) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(_args, 0, "", "")

    with tempfile.TemporaryDirectory(prefix="f03-publish-") as tmp:
        bundle = Path(tmp) / "bundle.json"
        bundle.write_text(json.dumps(envelope))
        try:
            result = publish.publish_bundle(bundle, Path(tmp), "0" * 40, run=git)
        except RecursionError as exc:
            raise AssertionError("deep statement escaped as RecursionError") from exc
    assert result.ok is False
    assert result.code == "STATEMENT_SHAPE"


@settings(max_examples=25, deadline=None, report_multiple_bugs=False)
@given(source=st.text(alphabet="abc xyz_\n", max_size=256))
def test_p2p_classifier_timeout_is_a_categorized_refusal(source: str) -> None:
    """A classifier child that times out is refused with an analysis-limit code."""
    collect = _need("cairnwork.p2p_collect")
    if not hasattr(collect, "_run_child"):
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("parent snapshot has no classifier child seam")
        raise AssertionError("p2p_collect._run_child seam is gone")
    nodeid = "tests/test_generated.py::test_case"
    with patch.object(collect, "_run_child", return_value=(b"", True, -9)):
        try:
            collect._run_classification(
                {nodeid},
                set(),
                {"tests/test_generated.py"},
                {
                    "test": {"tests/test_generated.py": source},
                    "base": {"tests/test_generated.py": "def test_case(): pass"},
                },
            )
        except collect.TestCommitRejected as exc:
            assert exc.code == "TEST_COMMIT_ANALYSIS_LIMIT"
        else:
            raise AssertionError("classifier timeout must be refused")

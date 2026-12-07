"""F03 resource-cap regression properties.

Family F03 (resource caps / recursion / timeouts). Generic rule: inputs beyond a size, depth,
or count cap must be explicitly refused or reported with an error category, must not hang or
crash, and cap-1 and cap+1 must not receive the same outcome.

Historical sources: c200b5e2fd (PR #2106); 8329887390 (PR #1692, Issue #1246);
c525e130b2 (PR #1664, Issue #1039); 535b095541 (PR #1540, Issue #766);
07ac35ad17 (PR #1294, Issue #1275); 6cd30d719f (PR #1274, Issue #1246);
7efa3df790 (PR #896, Issue #449); 9b5a7be518 (PR #696, Issue #690);
6b0c5890af (PR #686); d05b4c4c65 (PR #664); ab7ff4dab9 (PR #655).

These properties exercise the current tamper scanner's line cap, the P2P classifier's timeout
failure path, and attestation statement parsing's recursion failure path. The F03 family list
also includes changes whose resource behavior has no suitably bounded, direct input-level
property through the listed modules (for example ingress request draining and OS memory-limit
enforcement); those are not claimed as covered here.
"""

from __future__ import annotations

import base64
import importlib
import json
import os
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _need(name: str) -> Any:
    """Import a target lazily; parent-only source snapshots may omit target modules."""
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if exc.name == name and os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"target module unavailable in parent snapshot: {name}")
        raise


@settings(max_examples=25, deadline=None)
@given(oversized=st.booleans(), offset=st.integers(min_value=0, max_value=128))
def test_tamper_scan_refuses_overlong_added_lines(oversized: bool, offset: int) -> None:
    scanner = _need("cairnwork.tamper_scan")
    cap = scanner.MAX_LINE
    length = cap + 1 + offset if oversized else cap - offset
    findings = scanner.scan_added_lines("src/generated.py", [(3, "x" * length)])
    has_size_refusal = any(finding.rule == "long_line" for finding in findings)
    # The oracle follows the generated side of the boundary, not the scanner's comparison.
    assert has_size_refusal is oversized


@settings(max_examples=25, deadline=None)
@given(depth=st.integers(min_value=1_100, max_value=1_400))
def test_publish_statement_depth_is_reported_as_shape_error(depth: int) -> None:
    publish = _need("cairnwork_attest.publish")
    nested = b"[" * depth + b"0" + b"]" * depth
    envelope = json.dumps({"payload": base64.b64encode(nested).decode("ascii")}).encode()
    try:
        publish._read_and_check_bundle(Path("unused"), "0" * 40, verified=envelope)
    except publish.BundleError as exc:
        assert exc.code == "STATEMENT_SHAPE"
    else:
        raise AssertionError("over-deep statement must be refused")


@settings(max_examples=25, deadline=None)
@given(source=st.text(alphabet="abc xyz_\n", max_size=256))
def test_p2p_classifier_timeout_is_a_categorized_refusal(source: str) -> None:
    collect = _need("cairnwork.p2p_collect")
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

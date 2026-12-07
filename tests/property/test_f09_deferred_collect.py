"""F09 — pytest 收集到、靜態讀取端看不到的新測試必須拒絕；無法確認收集結果時 fail closed。

來源：3fa42a57d4396a83c2b32ab3755b54df1ffd6d8a (PR #2052, Issue #1792)；
1ac9a3f583 (PR #1670, Issue #974)；0d9f775fcc (PR #1195, Issue #1187)；
747f0be108 (PR #1199, Issue #1194)；5aa2a151e8 (PR #1025, Issue #994)。
"""

import contextlib
import os
from types import SimpleNamespace
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import cairnwork.deferred_tests as dt
from cairnwork import deferred_collected
from cairnwork.collect_reader import Collected, read_collected
from cairnwork.verifier_spec import VerifierSpec

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _patched(collect):
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(deferred_collected, "_exists", lambda task, file: True))
    stack.enter_context(mock.patch.object(deferred_collected, "_collect_all", collect))
    return stack


@PROP_SETTINGS
@given(
    names=st.lists(
        st.text(min_size=1, max_size=10, alphabet="abcdefghijklmnopqrstuvwxyz"),
        min_size=1,
        max_size=8,
    )
)
def test_collect_reader_returns_sorted_unique_ids_for_a_clean_record(names):
    target = "tests/test_generated.py"
    nodeids = tuple(f"{target}::test_{name}" for name in names)
    run = SimpleNamespace(
        spec=VerifierSpec("property", (target,), collect_only=True),
        returncode=0,
        forged=(),
        timed_out=False,
        survivors=0,
        mutated=(),
        report_too_big=False,
        log_too_big=False,
        recorded=True,
        outcomes={},
        collected=nodeids,
        collect_errors=(),
        collect_skipped=(),
        collection_finished=True,
        uncollected_exposed=None,
    )

    assert read_collected(run).ids == tuple(sorted(set(nodeids)))


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_deferred_check_rejects_any_new_collected_id_absent_from_reader(name):
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, commit, _paths, _run_id):
        return Collected(ids=() if commit == "base" else (nodeid,))

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect), pytest.raises(dt.TestCommitRejected, match="DEFERRED_TESTS_UNREADABLE"):
        deferred_collected.check(None, task, (path,), (), "property")


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_deferred_check_accepts_generated_ids_already_in_reader(name):
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, commit, _paths, _run_id):
        return Collected(ids=() if commit == "base" else (nodeid,))

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect):
        assert deferred_collected.check(None, task, (path,), (nodeid,), "property").ids == (nodeid,)


@PROP_SETTINGS
@given(failure=st.sampled_from(("timeout", "crash", "missing-record", "reader-error")))
def test_candidate_collect_failure_is_rejected_when_base_probe_is_readable(failure):
    path = "tests/test_generated.py"

    def collect(_ctx, commit, _paths, _run_id):
        if commit == "candidate":
            return None
        return Collected(ids=(f"{path}::test_base",))

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with (
        _patched(collect),
        pytest.raises(dt.TestCommitRejected, match="DEFERRED_TESTS_COLLECT_FAILED"),
    ):
        deferred_collected.check(None, task, (path,), (), f"property-{failure}")


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_an_id_already_collected_on_base_but_not_in_targets_is_not_rejected(name):
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, _commit, _paths, _run_id):
        return Collected(ids=(nodeid,))  # same on base and candidate: nothing is new

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect):
        deferred_collected.check(None, task, (path,), (), "property")

"""The runtime-source recorder may refuse a plain candidate verdict, never replace it."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from typing import cast

import pytest

from cairnwork import pipeline_judge, runtime_source
from cairnwork.collected_names import CollectedRecord
from cairnwork.core_request import VerifierObservation
from cairnwork.verifier_spec import VerifierSpec
from cairnwork.verify_context import VerifyContext


def _record(root: Path, *, shadow: bool, helper: bool) -> CollectedRecord:
    test = str(root / "tests" / "test_r.py")
    calc = str(root / "lib" / "calc.py")
    loaded = [("test_r", test), ("calc", calc)]
    imports: list[tuple[str, tuple[str, ...]]] = [
        (test, ("calc",)),
        (calc, ("colorsys",) if shadow else ("helper",)),
    ]
    if shadow:
        color = str(root / "lib" / "colorsys.py")
        loaded.append(("colorsys", color))
        imports.append((color, ("helper",)))
    if helper:
        helper_file = str(root / "lib" / "helper.py")
        loaded.append(("helper", helper_file))
        imports.append((helper_file, ()))
    return CollectedRecord(
        frozenset(),
        (),
        (),
        (),
        root=str(root),
        loaded_start=tuple(loaded),
        loaded_finish=tuple(loaded),
        imports=tuple(imports),
    )


def _judge(monkeypatch, tmp_path, *, plain_pass=True, record=None, record_why="", account=None,
           specs=None, record_fault=""):  # fmt: skip
    calls = []
    observed = []
    specs = specs or (VerifierSpec("v", ("tests/test_r.py",)),)
    task = SimpleNamespace(
        blackbox=None,
        repo=tmp_path,
        base_commit="b" * 40,
        import_paths=(),
        allowed_files=(),
        allow_deletions=False,
        require_protection="",
        test_commit=None,
    )
    result = SimpleNamespace(
        candidate_commit="c" * 40,
        task_id="task",
        attempt_id="attempt",
        logs=[],
        failure_evidence=[],
        verified=False,
        reason="",
    )
    ctx = cast(VerifyContext, SimpleNamespace(account=account))

    def run(_ctx, _judged, these, run_id, *, label_candidate, discard_private=False):
        calls.append((run_id, tuple(these), discard_private))
        recorded = any(s.record_fixtures for s in these)
        if recorded and record_fault == "raise":
            raise RuntimeError("recorder failed")
        if recorded and record_fault == "short":
            return ()
        passed = record_fault != "fail" if recorded else plain_pass
        return tuple(
            SimpleNamespace(
                spec=s,
                log_path=tmp_path / f"{run_id}.log",
                outcomes={},
                notes=(),
                observation=VerifierObservation(s.verifier_id, "a", "h", passed),
                collect_record=record if recorded else None,
                why=record_why if recorded else ("" if passed else "timed out"),
            )
            for s in these
        )

    def notarize(*args):
        observed.extend(args[6])
        passed = all(o.passed for o in args[6])
        return SimpleNamespace(
            verified=passed, status="VERIFIED" if passed else "FAILED", reason=""
        )

    core = SimpleNamespace(
        notarize=notarize,
        verdict=lambda *a, **k: SimpleNamespace(
            verified=all(o.passed for o in observed),
            status="VERIFIED" if all(o.passed for o in observed) else "FAILED",
            reason="",
        ),
    )
    monkeypatch.setattr(pipeline_judge, "_refuse_candidate_sys_path", lambda *_: None)
    monkeypatch.setattr(pipeline_judge, "run_verifiers", run)
    monkeypatch.setattr(pipeline_judge.failure_evidence, "capture_for_task", lambda *_: [])
    monkeypatch.setattr(pipeline_judge, "raise_for_env_skips", lambda *a, **k: None)
    monkeypatch.setattr(pipeline_judge, "explain", lambda *_: "")
    monkeypatch.setattr(runtime_source, "_changed", lambda *_: frozenset({"lib/helper.py"}))
    pipeline_judge.judge_candidate(task, specs, "digest", core, result, (), ctx, lambda *_: None)
    return result, calls, observed


def test_first_timeout_cannot_be_replaced_by_a_passing_second_run(monkeypatch, tmp_path):
    result, calls, observed = _judge(monkeypatch, tmp_path, plain_pass=False)
    assert not result.verified and len(calls) == 1
    assert not observed[0].passed and not calls[0][1][0].record_fixtures


@pytest.mark.parametrize("record_why", ["", "disagrees with the recorded session status"])
def test_spoiled_record_refuses_plain_pass(monkeypatch, tmp_path, record_why):
    record = _record(tmp_path, shadow=False, helper=True) if record_why else None
    result, calls, observed = _judge(monkeypatch, tmp_path, record=record, record_why=record_why)
    assert not result.verified and result.reason.startswith("RUNTIME_RECORD_UNAVAILABLE")
    assert len(calls) == 2 and calls[1][1][0].record_fixtures and not observed


def test_incomplete_import_snapshot_refuses_plain_pass(monkeypatch, tmp_path):
    record = replace(_record(tmp_path, shadow=False, helper=True), imports=())
    result, calls, observed = _judge(monkeypatch, tmp_path, record=record)
    assert not result.verified and result.reason.startswith("RUNTIME_RECORD_UNAVAILABLE")
    assert len(calls) == 2 and not observed


def test_missing_loaded_start_refuses_plain_pass(monkeypatch, tmp_path):
    record = replace(_record(tmp_path, shadow=False, helper=True), loaded_start=None)
    result, calls, observed = _judge(monkeypatch, tmp_path, record=record)
    assert not result.verified and result.reason.startswith("RUNTIME_RECORD_UNAVAILABLE")
    assert len(calls) == 2 and not observed


def test_changed_unreached_file_under_shadow_refuses_plain_pass(monkeypatch, tmp_path):
    record = _record(tmp_path, shadow=True, helper=True)
    result, calls, observed = _judge(monkeypatch, tmp_path, record=record)
    assert not result.verified and result.reason.startswith(runtime_source.CODE)
    assert len(calls) == 2 and not observed


def test_clean_record_without_shadow_keeps_plain_verdict(monkeypatch, tmp_path):
    record = _record(tmp_path, shadow=False, helper=True)
    result, calls, observed = _judge(monkeypatch, tmp_path, record=record)
    assert result.verified and len(calls) == 2
    assert calls[0][2] is False and calls[1][2] is True
    assert len(observed) == 1 and observed[0].passed


def test_account_runs_each_spec_once_without_recorder(monkeypatch, tmp_path):
    specs = (VerifierSpec("a", ("tests/test_r.py",)), VerifierSpec("b", ("tests/test_s.py",)))
    result, calls, observed = _judge(monkeypatch, tmp_path, account=object(), specs=specs)
    assert result.verified and len(calls) == 1 and len(calls[0][1]) == 2
    assert all(not spec.record_fixtures for spec in calls[0][1])
    assert len(observed) == 2


def test_plain_failure_never_consults_recorder(monkeypatch, tmp_path):
    result, calls, observed = _judge(
        monkeypatch,
        tmp_path,
        plain_pass=False,
        record=_record(tmp_path, shadow=True, helper=True),
    )
    assert not result.verified and len(calls) == 1
    assert len(observed) == 1 and not observed[0].passed


@pytest.mark.parametrize(
    ("record_fault", "detail"),
    [
        ("raise", "recorder failed"),
        ("short", "run is incomplete"),
        ("fail", "record is incomplete"),
    ],
)
def test_recorder_fault_refuses_plain_pass(monkeypatch, tmp_path, record_fault, detail):
    result, calls, observed = _judge(
        monkeypatch,
        tmp_path,
        record=_record(tmp_path, shadow=False, helper=True),
        record_fault=record_fault,
    )
    assert (
        not result.verified
        and result.reason == f"RUNTIME_RECORD_UNAVAILABLE: candidate runtime source {detail}"
    )
    assert len(calls) == 2 and not observed

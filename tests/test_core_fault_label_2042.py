"""Issue #2042: a Core fault carries the CORE_FAULT label; verdicts and output unchanged."""

from types import SimpleNamespace
from typing import Any, cast

import pytest
from conftest import commit_change, git

from cairnwork import deferred_collected, p2p
from cairnwork.core_request import AcceptanceSpec, VerifierObservation
from cairnwork.notary import CORE_ERROR, Notary
from cairnwork.notary_verify import _safe_type, fault_type
from cairnwork.reasons import verdict_reason

PASS = (VerifierObservation("pytest", "artifact-1", "sha256:" + "e" * 64, True),)
FAIL = (VerifierObservation("pytest", "artifact-1", "sha256:" + "e" * 64, False),)


class _Unserialisable(dict):
    def items(self):
        raise ValueError("cannot freeze")

    def __iter__(self):
        raise ValueError("cannot freeze")


def _raise(_request):
    raise RuntimeError("core down")


FAULTS = [
    (_raise, "RuntimeError"),
    (lambda _r: None, "TypeError"),  # cannot unpack: raised inside the Core call
    (lambda _r: (200, "VERIFIED"), "MALFORMED_CORE_RESPONSE"),
    (lambda _r: (200, _Unserialisable(a=1)), "UNSERIALISABLE_CORE_RESPONSE"),
]


def _notarize(notary, repo, obs=PASS, attempt="a1"):
    base = git(repo, "rev-parse", "HEAD")
    head = commit_change(repo, {"src/a.py": f"x = {attempt!r}\n"})
    s = AcceptanceSpec("task-1", "sha256:" + "c" * 64, ("pytest",), ("src/a.py",), False)
    verdict = notary.notarize("task-1", attempt, s, repo, base, head, obs)
    return verdict, notary.verdict("task-1", attempt, expected_candidate=head)


@pytest.mark.parametrize(("core", "error_type"), FAULTS)
def test_core_fault_never_verifies_is_labelled_and_not_recalled(repo, tmp_path, core, error_type):
    calls = []

    def counted(request):
        calls.append(1)
        return core(request)

    notary = Notary(tmp_path / "n.sqlite", core_verify=counted)
    verdict, recorded = _notarize(notary, repo)

    assert not verdict.verified and recorded is not None and not recorded.verified
    assert verdict.status == CORE_ERROR and verdict.http_status == 0
    assert verdict.response["error"] == {
        "code": CORE_ERROR,
        "type": error_type,
        "class": "CORE_FAULT",
    }
    assert recorded.response["error"]["class"] == "CORE_FAULT"
    reason = verdict_reason(False, verdict, recorded)
    assert reason.startswith(f"CORE_FAULT: {error_type} (service fault, not evidence")
    assert "not retried" in reason
    assert len(calls) == 1  # nothing in the judging path re-calls Core


def test_a_core_reply_carrying_the_fault_class_is_not_labelled(repo, tmp_path):
    replies = [
        (500, {"error": {"code": "INTERNAL", "class": "CORE_FAULT", "type": "Boom"}}),
        (422, {"error": {"code": "IDENTITY_MISMATCH", "class": "CORE_FAULT", "type": "x"}}),
        (422, {"error": {"code": "CORE_ERROR", "class": "CORE_FAULT", "type": "RuntimeError"}}),
        (200, {"error": {"class": "CORE_FAULT", "type": None}}),
        (200, {"error": {"class": "CORE_FAULT", "type": "::error::x"}}),
        (
            200,
            {
                "verification": {"status": "FAILED_VERIFICATION", "integrity": "VALID"},
                "error": {"class": "CORE_FAULT", "type": "x"},
            },
        ),
    ]
    for index, reply in enumerate(replies):
        notary = Notary(tmp_path / f"n{index}.sqlite", core_verify=lambda _r, reply=reply: reply)
        verdict, recorded = _notarize(notary, repo, attempt=f"c{index}")
        reason = verdict_reason(False, verdict, recorded)
        assert not verdict.verified
        assert "CORE_FAULT" not in reason, (reply, reason)
        assert verdict.http_status == reply[0], reply


@pytest.mark.parametrize(
    "reply",
    [
        (422, {"error": {"code": "IDENTITY_MISMATCH", "type": "RuntimeError"}}),
        (422, {"error": {"code": "X"}}),
        (200, {"verification": {"status": "FAILED_VERIFICATION", "integrity": "VALID"}}),
        (200, {"verification": {"status": "IDENTITY_MISMATCH", "integrity": "VALID"}}),
    ],
)
def test_core_status_replies_are_not_relabelled_as_a_fault(repo, tmp_path, reply):
    notary = Notary(tmp_path / "n.sqlite", core_verify=lambda _r: reply)
    verdict, recorded = _notarize(notary, repo)
    assert not verdict.verified
    assert "CORE_FAULT" not in str(verdict.response)
    assert not verdict_reason(False, verdict, recorded).startswith("CORE_FAULT")


def test_ordinary_rejection_and_pass_output_is_unchanged(repo, tmp_path):
    notary = Notary(tmp_path / "n.sqlite")
    verdict, recorded = _notarize(notary, repo, FAIL, "a1")
    assert not verdict.verified and verdict.status == "FAILED_VERIFICATION"
    assert verdict_reason(False, verdict, recorded) == "CORE_FAILED_VERIFICATION"
    assert "class" not in str(verdict.response)

    verdict, recorded = _notarize(notary, repo, PASS, "a2")
    assert verdict.verified and recorded is not None and recorded.verified
    assert verdict_reason(True, verdict, recorded) == "CORE_VERIFIED"
    assert "CORE_FAULT" not in str(verdict.response)


def test_p2p_candidate_run_passes_the_unusable_label_flag(monkeypatch):
    seen = {}

    class _Plan:
        spec = object()
        timeout = 7

    class _Result:
        attempt_id = "att"

    class _Run:
        log_path = "/nonexistent/dir/log"

    def fake(ctx, commit, specs, run_id, **kwargs):
        seen.update(kwargs)
        return (_Run(),)

    monkeypatch.setattr(p2p, "run_verifiers", fake)
    p2p._run_once(object(), _Plan(), "note", None, "c", _Result(), cast(Any, None), "tag")
    assert seen["label_candidate"] is True and seen["timeout"] == 7 and seen["note"] == "note"


def test_the_collect_run_does_not_pass_the_candidate_label(monkeypatch):
    seen = {}

    def fake(ctx, commit, specs, run_id, **kwargs):
        seen.update(kwargs)
        raise RuntimeError("collect broke")

    monkeypatch.setattr(deferred_collected, "run_verifiers", fake)
    assert deferred_collected._collect(object(), "c", ("tests/a.py",), "rid") is None
    assert "label_candidate" not in seen  # #2015: collect runs on test/base commits, not candidates


def test_core_status_zero_with_the_fault_keys_is_not_labelled(repo, tmp_path):
    # r2: Core status 0 may copy the notary fault shape; it must not win the label
    forged = (0, {"error": {"code": "CORE_ERROR", "class": "CORE_FAULT", "type": "RuntimeError"}})
    notary = Notary(tmp_path / "n.sqlite", core_verify=lambda _r: forged)
    verdict, recorded = _notarize(notary, repo)
    assert not verdict.verified and recorded is not None and not recorded.verified
    assert "CORE_FAULT" not in str(verdict.response)
    reason = verdict_reason(False, verdict, recorded)
    assert "CORE_FAULT" not in reason and "RuntimeError" not in reason


def test_long_or_illegal_fault_type_is_not_rendered(repo, tmp_path):
    long_name = "A" * 500
    odd_name = "bad name\n::error:: <script>"
    for index, name in enumerate((long_name, odd_name)):
        exc_class = type(name, (Exception,), {})

        def raising(_request, exc_class=exc_class):
            raise exc_class("core down")

        notary = Notary(tmp_path / f"t{index}.sqlite", core_verify=raising)
        verdict, recorded = _notarize(notary, repo, attempt=f"t{index}")
        reason = verdict_reason(False, verdict, recorded)
        assert name not in reason and "A" * 65 not in reason and "::error::" not in reason
        assert len(reason) < 200, reason
        assert reason.startswith("CORE_FAULT: unknown (service fault"), reason


def _notary_fault_row(error_type="RuntimeError", code=CORE_ERROR):
    return {"error": {"code": code, "class": "CORE_FAULT", "type": error_type}}


def test_missing_http_status_attribute_is_not_labelled_and_does_not_raise():
    # r3: a stand-in without http_status must read the plain status, never CORE_FAULT, and not raise
    shown = SimpleNamespace(status="VERIFIED", reason="", response=_notary_fault_row())
    verdict = SimpleNamespace(status="VERIFIED", reason="")
    assert verdict_reason(False, verdict, shown) == "CORE_NOT_VERIFIED"
    shown_failed = SimpleNamespace(
        status="FAILED_VERIFICATION", reason="", response=_notary_fault_row()
    )
    verdict_failed = SimpleNamespace(status="FAILED_VERIFICATION", reason="")
    assert verdict_reason(False, verdict_failed, shown_failed) == "CORE_FAILED_VERIFICATION"


def test_fault_type_needs_code_core_error_as_well_as_class_and_status_zero():
    assert fault_type(_notary_fault_row(), 0) == "RuntimeError"
    assert fault_type(_notary_fault_row(code="INTERNAL"), 0) is None
    assert fault_type(_notary_fault_row(code="X"), 0) is None
    assert fault_type(_notary_fault_row(), 500) is None
    assert fault_type(_notary_fault_row(), None) is None


@pytest.mark.parametrize("status", [False, True, 0.0])
def test_non_int_core_status_is_never_labelled_a_fault(repo, tmp_path, status):
    # #2042 r4: bool and float statuses are Core's own format error, never the notary's CORE_FAULT
    notary = Notary(tmp_path / "n.sqlite", core_verify=lambda _r: (status, _notary_fault_row()))
    verdict, recorded = _notarize(notary, repo)
    assert not verdict.verified and recorded is not None and not recorded.verified
    assert "CORE_FAULT" not in str(verdict.response)
    assert "CORE_FAULT" not in verdict_reason(False, verdict, recorded)


def test_bool_and_float_zero_statuses_are_not_fault_labels():
    assert fault_type(_notary_fault_row(), False) is None
    assert fault_type(_notary_fault_row(), cast(Any, 0.0)) is None
    assert _safe_type(None) == "unknown"


def test_safe_type_keeps_a_64_character_token_and_rejects_65():
    assert _safe_type("A" * 64) == "A" * 64
    assert _safe_type("A" * 65) == "unknown"


def test_safe_type_turns_a_trailing_newline_into_unknown():
    assert _safe_type("RuntimeError\n") == "unknown"
    assert _safe_type("RuntimeError") == "RuntimeError"

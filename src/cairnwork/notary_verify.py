"""Readback-verification helpers for the Notary (split out of notary.py for the 400-line cap).

Pure functions and the constants they need: canonical JSON/digest, the request hash set, and the
checks that decide whether a stored row is a genuine Core-VERIFIED verdict for the right columns.
Behaviour is unchanged — this is a move, not a logic change. Depends only on cairnwork_protocol and
the standard library, so it never imports notary.py (no cycle).
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from typing import Any

from cairnwork import protection
from cairnwork.conftest_check import conftest_of
from cairnwork.deferred_overlay import deleted_of
from cairnwork_protocol import (
    acceptance_contract_hash,
    change_set_hash,
    evidence_bundle_hash,
    verification_plan_hash,
)

CORE_ERROR = "CORE_ERROR"
CORE_FAULT = "CORE_FAULT"  # #2042: class label for a Core raise / malformed / unserialisable reply


def fault_response(error_type: str) -> dict[str, Any]:
    """The stored reply for a Core fault: code stays CORE_ERROR, the class and type are recorded."""
    return {"error": {"code": CORE_ERROR, "type": error_type, "class": CORE_FAULT}}


def fault_type(response: Any, http_status: int | None) -> str | None:
    """The error type when the notary recorded a Core fault, else None (verdict-neutral label).

    Only a row the notary wrote (http 0, code CORE_ERROR, class CORE_FAULT) counts: a reply Core
    sent can carry the same class key and must not be relabelled as a service fault (#2042).
    """
    error = response.get("error") if isinstance(response, dict) else None
    if (
        type(http_status) is int
        and http_status == 0
        and isinstance(error, dict)
        and error.get("code") == CORE_ERROR
        and error.get("class") == CORE_FAULT
    ):
        return _safe_type(error.get("type"))
    return None


_SAFE_TYPE = re.compile(r"[A-Za-z0-9_.-]{1,64}")


def _safe_type(value: Any) -> str:
    """#2042 r2: the type is rendered into a reason, so only a short plain token is shown."""
    if value is None:
        return "unknown"
    text = str(value)
    return text if _SAFE_TYPE.fullmatch(text) else "unknown"


_HASH_KEYS = (
    "acceptance_contract_hash",
    "change_set_hash",
    "verification_plan_hash",
    "evidence_bundle_hash",
)


def _status_and_integrity(response: dict[str, Any]) -> tuple[str, str]:
    verification = response.get("verification")
    if isinstance(verification, dict):
        return str(verification.get("status")), str(verification.get("integrity"))
    error = response.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    return str(code or CORE_ERROR), "UNKNOWN"


def _is_verified(
    http_status: int,
    status: str,
    integrity: str,
    response: dict[str, Any],
    request: dict[str, Any],
    request_hash: str,
) -> bool:
    if http_status != 200 or status != "VERIFIED" or integrity != "VALID":
        return False
    try:
        if _digest(request) != request_hash:
            return False
    except (ValueError, RecursionError):  # #923: parses as JSON but cannot be re-serialised
        return False
    echoed = response.get("hashes")
    expected = _request_hashes(request)
    if not isinstance(echoed, dict):
        return False
    return all(expected[key] is not None and echoed.get(key) == expected[key] for key in _HASH_KEYS)


def nonempty_fields(**fields: Any) -> dict[str, Any]:
    """Optional request and binding keys (#292): present only when set, so a request or binding
    without them stays byte-identical (and so do its digest and binding_hash)."""
    return {key: value for key, value in fields.items() if value}


def binding_extras(task: Any, plan: Any, test_files: Any = ()) -> dict[str, Any]:
    """A receipt binding's optional keys (#292) for a verify task: its import paths and, #303, the
    blackbox declaration's commitment and the protection level of the verifier ids Core will
    require (the task's verifiers, the P2P plan's and the declared checks; judge_candidate checks
    it against the ids it gives Core). #798: the test files the test commit deleted."""
    ids = [verifier_id for verifier_id, _ in task.verifiers]
    ids += [plan.spec.verifier_id] if plan is not None and plan.spec is not None else []
    ids += [check.verifier_id for check in task.blackbox.checks] if task.blackbox else []
    found = protection.level(ids)
    return nonempty_fields(
        import_paths=list(task.import_paths),
        blackbox_commitment=task.blackbox.commitment() if task.blackbox else "",
        protection="" if found == protection.NONE else found,
        deleted_test_paths=sorted(deleted_of(test_files)),
        conftest_paths=list(conftest_of(test_files)),
    )


def binding_hash(binding: dict[str, Any]) -> str:
    """The requirements_hash an external candidate's contract carries for its binding (#229)."""
    return _digest(binding)


def _columns_match(
    request: dict[str, Any], task_id: str, attempt_id: str, base: str, candidate: str,
    binding: Any = None,
) -> bool:  # fmt: skip
    """A row's key and commit columns must be the ones its stored request was built for. With a
    binding (#229) the target is its executed tree, and it names this base and head (candidate)
    and hashes to the contract's requirements_hash."""
    change_set, contract = request.get("change_set"), request.get("acceptance_contract")
    if not isinstance(change_set, dict) or not isinstance(contract, dict):
        return False
    target = f"git-commit:{candidate}"
    if binding is not None:
        named = isinstance(binding, dict) and [binding.get("base"), binding.get("head")]
        if named != [base, candidate] or contract.get("requirements_hash") != binding_hash(binding):
            return False
        target = f"git-tree:{binding.get('executed_tree')}"
    return (
        contract.get("contract_id") == task_id
        and change_set.get("change_set_id") == f"{task_id}/{attempt_id}"
        and change_set.get("source_revision") == f"git-commit:{base}"
        and change_set.get("target_revision") == target
    )


def _request_hashes(request: dict[str, Any]) -> dict[str, str | None]:
    try:
        return {
            "acceptance_contract_hash": acceptance_contract_hash(request["acceptance_contract"]),
            "change_set_hash": change_set_hash(request["change_set"]),
            "verification_plan_hash": verification_plan_hash(request["verification_plan"]),
            "evidence_bundle_hash": evidence_bundle_hash(request["evidence_bundle"]),
        }
    except (KeyError, TypeError, ValueError):
        return dict.fromkeys(_HASH_KEYS)


def _dumps(value: dict[str, Any]) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _frozen(value: dict[str, Any]) -> dict[str, Any]:
    return json.loads(_dumps(value))


def _digest(value: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(_dumps(value).encode("utf-8")).hexdigest()


def call_core(
    core_verify: Callable[[dict[str, Any]], tuple[int, dict[str, Any]]], request: dict[str, Any]
) -> tuple[int, dict[str, Any]]:
    """One Core call; a raise, a malformed reply or an unserialisable one is a CORE_FAULT record."""
    try:
        http_status, response = core_verify(request)
    except Exception as exc:  # noqa: BLE001 - any Core failure is recorded as not verified
        if isinstance(exc, (RecursionError, MemoryError)):  # request-inducible resource exhaustion
            return 0, {"error": {"code": CORE_ERROR, "type": type(exc).__name__}}
        return 0, fault_response(type(exc).__name__)
    if type(http_status) is not int:
        # #2042 r4: a non-int status (bool, float, ...) is Core's own format error, like status 0
        return 0, {"error": {"code": CORE_ERROR, "type": "CORE_STATUS_INVALID"}}
    if http_status == 0:
        # #2042 r2: Core's own status 0 is a format error; it must not carry the notary's CORE_FAULT
        return 0, {"error": {"code": CORE_ERROR, "type": "CORE_STATUS_ZERO"}}
    if not isinstance(response, dict):
        return 0, fault_response("MALFORMED_CORE_RESPONSE")
    try:
        return http_status, _frozen(response)
    except (TypeError, ValueError, RecursionError):
        return 0, fault_response("UNSERIALISABLE_CORE_RESPONSE")

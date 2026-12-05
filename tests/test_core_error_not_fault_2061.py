"""#2061: a request-inducible Core raise (RecursionError, MemoryError) is a plain CORE_ERROR, not
labelled CORE_FAULT; the verdict stays not verified. Other raises keep the label."""

from types import SimpleNamespace
from typing import Any

import pytest

from cairnwork.notary_verify import call_core
from cairnwork.reasons import verdict_reason


def _raiser(exc):
    def core(_request):
        raise exc

    return core


class _DeepRec(RecursionError):
    pass


class _BigMem(MemoryError):
    pass


@pytest.mark.parametrize("exc", [RecursionError("x"), MemoryError(), _DeepRec("x"), _BigMem()])
def test_request_inducible_raise_is_not_core_fault(exc):
    status, response = call_core(_raiser(exc), {})
    assert status == 0
    assert response["error"]["code"] == "CORE_ERROR"
    assert response["error"]["type"] == type(exc).__name__
    assert "class" not in response["error"]
    shown: Any = SimpleNamespace(
        reason="", response=response, http_status=status, status="CORE_ERROR"
    )
    reason = verdict_reason(False, shown, shown)
    assert "CORE_FAULT" not in reason
    assert "not evidence about your change" not in reason


def test_other_raise_keeps_core_fault_label():
    status, response = call_core(_raiser(RuntimeError("x")), {})
    assert status == 0 and response["error"]["class"] == "CORE_FAULT"

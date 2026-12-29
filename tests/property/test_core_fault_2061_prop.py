"""#2061 (Issue #2042, #2015): a reason reads CORE_FAULT only for a fault the notary itself
recorded (a Core raise, a non-dict reply, an unserialisable one), never for something Core sent;
and the p2p candidate run asks for the unusable-run label. (RecursionError and MemoryError raised
by Core were later made plain errors, see test_f03_more.py.)"""

from __future__ import annotations

import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import p2p
from cairnwork.notary import Notary
from cairnwork.reasons import verdict_reason

TYPE_LIMIT = 64  # the longest fault type a reason shows
PLAIN = re.compile(rf"[A-Za-z0-9_.-]{{1,{TYPE_LIMIT}}}")
TAIL = "(service fault, not evidence about your change; not retried)"
RAISES = [RuntimeError, ValueError, TypeError, KeyError, OSError]
NOT_A_DICT = st.one_of(st.none(), st.text(max_size=5), st.lists(st.integers(), max_size=2))
FAULTS = st.one_of(
    st.tuples(st.just("raise"), st.sampled_from(RAISES)),
    st.tuples(st.just("malformed"), NOT_A_DICT),
    st.tuples(st.just("unserialisable"), st.sampled_from([object(), float("nan"), {1}])),
)
TYPES = st.one_of(
    st.text(alphabet="Ab9_.-", min_size=1, max_size=TYPE_LIMIT + 2),
    st.text(alphabet="a: \n%", max_size=8),
    st.none(),
)


def _recorded(core: Any) -> tuple[int, dict[str, Any]]:
    """What the notary stores for one call of ``core``."""
    with tempfile.TemporaryDirectory() as tmp:
        return Notary(Path(tmp) / "n.sqlite", core_verify=core)._call_core({})


def _reason(http_status: Any, response: Any) -> str:
    row = SimpleNamespace(
        reason="", response=response, http_status=http_status, status="CORE_ERROR"
    )
    return verdict_reason(False, row, row)


@given(FAULTS, st.sampled_from([200, 422, 500]))
@example(("raise", RuntimeError), 200)
@example(("malformed", None), 200)
@example(("unserialisable", object()), 200)
def test_a_fault_the_notary_records_reads_core_fault(fault: tuple[str, Any], status: int) -> None:
    """A raise, a non-dict reply or an unserialisable one is stored with status 0 and code
    CORE_ERROR, and its reason names the fault type as a service fault."""
    kind, value = fault

    def core(_request: dict[str, Any]) -> Any:
        if kind == "raise":
            raise value("down")
        return status, value if kind == "malformed" else {"x": value}

    named = {
        "malformed": "MALFORMED_CORE_RESPONSE",
        "unserialisable": "UNSERIALISABLE_CORE_RESPONSE",
    }
    http_status, response = _recorded(core)
    assert http_status == 0
    assert response["error"]["code"] == "CORE_ERROR"
    expected = named[kind] if kind in named else value.__name__
    assert _reason(http_status, response) == f"CORE_FAULT: {expected} {TAIL}"


@given(
    st.one_of(st.sampled_from([0, 200, 422, 500]), st.booleans(), st.just(0.0), st.none()),
    st.sampled_from(["CORE_ERROR", "IDENTITY_MISMATCH", "INTERNAL"]),
    TYPES,
)
@example(0, "CORE_ERROR", "RuntimeError")
@example(False, "CORE_ERROR", "RuntimeError")
@example(422, "CORE_ERROR", "RuntimeError")
def test_a_reply_core_sent_is_never_labelled(status: Any, code: str, kind: Any) -> None:
    """Whatever status Core answers with, a fault class in its own reply is not a CORE_FAULT."""
    reply = {"error": {"code": code, "type": kind, "class": "CORE_FAULT"}}
    http_status, response = _recorded(lambda _request: (status, dict(reply)))
    assert "CORE_FAULT" not in _reason(http_status, response)


@given(TYPES)
@example("a" * TYPE_LIMIT)
@example("a" * (TYPE_LIMIT + 1))
@example("x\n")
@example("::error::x")
@example(None)
def test_only_a_short_plain_fault_type_is_shown(kind: str | None) -> None:
    """A stored fault type of up to 64 of ``A-Za-z0-9_.-`` is shown; anything else is unknown."""
    error = {"code": "CORE_ERROR", "type": kind, "class": "CORE_FAULT"}
    shown = kind if kind is not None and PLAIN.fullmatch(kind) else "unknown"
    assert _reason(0, {"error": error}) == f"CORE_FAULT: {shown} {TAIL}"


@given(st.sampled_from(["p", "b"]), st.integers(1, 999), st.text(alphabet="abc1-", max_size=8))
@example("p", 7, "att")
def test_the_p2p_candidate_run_asks_for_the_unusable_label(tag: str, t: int, attempt: str) -> None:
    """The p2p candidate run passes ``label_candidate=True`` to ``run_verifiers``."""
    seen: list[Any] = []
    run = SimpleNamespace(log_path="/nonexistent/dir/log")

    def run_verifiers(*_args: Any, **kwargs: Any) -> tuple[Any]:
        seen.append(kwargs.get("label_candidate", False))
        return (run,)

    plan = cast(Any, SimpleNamespace(timeout=t))
    result = cast(Any, SimpleNamespace(attempt_id=attempt))
    none = cast(Any, None)
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(p2p, "run_verifiers", run_verifiers)
        got = p2p._run_once(none, plan, "{}", none, "c0", result, none, tag)
    assert got is run
    assert seen == [True]

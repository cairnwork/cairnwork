"""A test commit with no source is refused before it is burned (de1347d2, 46be9b2d).

Nothing is fetched: an origin over ``file://`` is outside the protocol allow-list, so the probe
fails at once."""

import sys
from contextlib import contextmanager
from types import SimpleNamespace

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

FEW = settings(max_examples=8, deadline=None)
OID = st.from_regex(r"[0-9a-f]{40}", fullmatch=True)


class _Burned(Exception):
    """The run got past the pre-burn checks to the clone."""


def _task(oid: str, origin: str) -> SimpleNamespace:
    return SimpleNamespace(
        test_commit=oid, repo="/nonexistent", base_commit="0" * 40, test_store=None,
        origin_url=origin,
    )  # fmt: skip


def _refusal(run) -> str:
    """The refusal code ``run`` ends with; "" when it goes on to use up the test commit."""
    try:
        run()
    except _Burned:
        return ""
    except Exception as exc:  # noqa: BLE001 - IntakeRefused or TestCommitRejected: by its code
        code = getattr(exc, "code", None)
        if not isinstance(code, str):
            raise
        return code
    return ""


def _verify(task) -> None:
    from cairnwork import verify_candidate

    @contextmanager
    def scratch(*_a, **_k):
        raise _Burned
        yield

    with pytest.MonkeyPatch.context() as patch:
        for name in ("_check_parent", "never_seen", "_burn"):
            patch.setattr(verify_candidate, name, lambda *_a, **_k: None)
        patch.setattr(verify_candidate, "_scratch", scratch)
        ctx = SimpleNamespace(account=None, python=sys.executable)
        result = SimpleNamespace(attempt_id="a")
        intake = SimpleNamespace()
        verify_candidate._judge(intake, task, "s", (), "c" * 40, None, result, ctx)


@FEW
@given(oid=OID)
def test_verify_refuses_a_test_commit_with_no_source(oid):
    assert _refusal(lambda: _verify(_task(oid, ""))) == "TEST_ORIGIN_NOT_CONFIGURED"


@FEW
@given(oid=OID, host=st.from_regex(r"[a-z]{3,8}", fullmatch=True))
def test_verify_refuses_an_unreachable_origin(oid, host):
    task = _task(oid, f"file:///nonexistent/{host}")
    assert _refusal(lambda: _verify(task)) == "TEST_ORIGIN_UNREACHABLE"


@pytest.mark.parametrize("origin", ["", "file:///nonexistent/repo"])
@FEW
@given(oid=OID)
def test_the_worker_path_refuses_before_the_worker_starts(origin, oid):
    from cairnwork import pipeline_judge

    wanted = "TEST_ORIGIN_UNREACHABLE" if origin else "TEST_ORIGIN_NOT_CONFIGURED"
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(pipeline_judge, "never_seen", lambda *_a: None)
        task = _task(oid, origin)
        assert _refusal(lambda: pipeline_judge.tests_unused(task, claim=False)) == wanted


@pytest.mark.parametrize(
    "origin, code",
    [("", "TEST_ORIGIN_NOT_CONFIGURED"), ("file:///nonexistent/repo", "TEST_ORIGIN_UNREACHABLE")],
    ids=["no_origin", "unreachable"],
)
@FEW
@given(oid=OID)
def test_only_a_store_that_holds_the_commit_replaces_the_origin(origin, code, oid):
    from cairnwork.preburn_source import source_problem

    asked = []

    def store(held: bool) -> SimpleNamespace:
        return SimpleNamespace(has=lambda commit: asked.append(commit) or held)

    task = _task(oid, origin)
    task.test_store = store(True)
    assert source_problem(task) is None
    task.test_store = store(False)
    problem = source_problem(task)
    assert problem is not None and problem[0] == code
    assert asked == [oid, oid]

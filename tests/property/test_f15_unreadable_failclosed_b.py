"""F15 (part 2): fail-closed on unreadable input; mechanical split of the sibling file."""

from __future__ import annotations

import importlib
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, TypeVar
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st


def _module(name: str) -> Any:
    try:
        return importlib.import_module(name)
    except ModuleNotFoundError as exc:
        if os.environ.get("PROP_PARENT_MODE") == "1" and exc.name == name:
            pytest.skip(f"parent has no target module {name}")
        raise


def _symbol(module: Any, name: str) -> Any:
    try:
        return getattr(module, name)
    except AttributeError:
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"parent has no target symbol {module.__name__}.{name}")
        raise


_E = TypeVar("_E", bound=BaseException)


def _raised(call: Any, expected: type[_E]) -> _E:
    """The ``expected`` refusal ``call`` raises; any other outcome is an assertion failure (so a
    parent that lets a raw OSError/ValueError escape, or returns, is red by assertion)."""
    try:
        call()
    except Exception as exc:  # noqa: BLE001 - classified by the assertion below
        assert isinstance(exc, expected), (
            f"{type(exc).__name__} escaped, not {expected.__name__}: {exc}"
        )
        return exc
    raise AssertionError(f"no {expected.__name__} was raised")


def _runtime_call(base: str) -> tuple[Any, list[tuple[str, ...]]]:
    runtime = _module("cairnwork.runtime_source")
    refusal = _symbol(runtime, "refusal")
    seen: list[tuple[str, ...]] = []

    def recording(_repo: Path, *args: str, **_kwargs: Any) -> bytes:
        seen.append(args)
        return b""

    with tempfile.TemporaryDirectory() as directory:
        task = SimpleNamespace(repo=Path(directory), base_commit=base)
        with mock.patch.object(runtime, "run_git_bytes", recording):
            result = refusal("", [], task, "candidate", (), SimpleNamespace(failure_evidence=[]))
    return result, seen


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(task_id=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789", min_size=1, max_size=12))
def test_failed_issue_request_read_error_is_named(task_id: str) -> None:
    issue_task = _module("cairnwork.issue_task")
    rejected = _symbol(issue_task, "IssueRefused")
    bound = SimpleNamespace(task_id=task_id, card_hash="card", status="FAILED")
    want = {"card_hash": "card"}
    unreadable = getattr(
        issue_task, "RequestUnreadable", type("RequestUnreadable", (ValueError,), {})
    )
    error = unreadable("bad request")
    caught = _raised(
        lambda: issue_task.adoptable(bound, lambda _task: (_ for _ in ()).throw(error), want),
        rejected,
    )
    assert caught.code == "TASK_BOUND_REQUEST_UNREADABLE"


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(pid=st.integers(min_value=1, max_value=999999))
def test_malformed_pidpath_output_is_unknown(pid: int) -> None:
    account = _symbol(_module("cairnwork.verifier_account"), "VerifierAccount")
    out = f"{pid}\t/a\n{pid}\t/b\n{pid}\0/c\0{pid}\0/d\0"
    fake = SimpleNamespace(returncode=0, stdout=out, stderr="")
    me = account.__new__(account)
    va = _module("cairnwork.verifier_account")
    with (
        mock.patch.object(va.subprocess, "run", return_value=fake),
        mock.patch.object(account, "wrap", lambda _self, argv, _deadline: argv),
        mock.patch.object(account, "python", "python3", create=True),
    ):
        assert me._real_paths([pid]) is None


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(name=st.text(alphabet="abcdefghij", min_size=1, max_size=8))
def test_symlink_above_test_root_is_untargetable(name: str) -> None:
    links = _module("cairnwork.p2p_links")
    task = SimpleNamespace(repo=Path("/repo"), base_commit="base", test_roots=(f"{name}/unit",))
    raw = f"120000 blob {'a' * 40}\t{name}\0".encode()
    with mock.patch.object(links, "run_git_bytes", return_value=raw):
        _names, found = links.base_tree(task)
    assert found == [name]


def test_publish_git_never_lets_a_partial_clone_fetch_lazily() -> None:
    publish = _module("cairnwork_attest.publish")
    publish.git_executable()  # cached: find the real git before the fake answers
    seen: list[dict[str, str]] = []

    def run(argv: list[str], **kw: Any) -> SimpleNamespace:
        seen.append(dict(kw["env"]))
        return SimpleNamespace(args=argv, returncode=0, stdout=b"", stderr=b"")

    with (
        mock.patch.object(publish.subprocess, "run", side_effect=run),
        mock.patch.object(publish, "config_hooks_off", return_value=[]),
        mock.patch.object(publish, "require_no_lazy_fetch", create=True),
    ):
        publish._git(Path("/repo"), "rev-parse", "HEAD")
    assert seen and seen[0].get("GIT_NO_LAZY_FETCH") == "1"


def test_foreign_allow_line_is_not_a_denial() -> None:
    judge = _module("cairnwork.deny_judge")
    line = json.dumps(
        {
            "eventMessage": "Sandbox: daemon(7) allow file-read-data /tmp/x",
            "timestamp": "2026-11-05 08:00:00.000001+0800",
        }
    )
    try:
        event = judge._event(line, judge.Window("ours"))
    except Exception as exc:  # noqa: BLE001
        raise AssertionError(
            f"a foreign allow line was refused as {type(exc).__name__}: {exc}"
        ) from exc
    assert event[-2] is None


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(directory=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10))
def test_new_task_directory_refusal_explains_the_actual_cause(directory: str) -> None:
    taskpaths = _module("cairnwork.taskpaths")
    rejected = _symbol(_module("cairnwork.pipeline"), "TaskRejected")
    with mock.patch.object(taskpaths, "run_git", return_value=""):
        with pytest.raises(rejected) as caught:
            taskpaths.check_task_paths(Path("/repo"), "base", (f"{directory}/new.py",), ())
    assert caught.value.code == "TASK_PATH_PARENT_INVALID"
    assert "new directories are refused" in str(caught.value)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(sha=st.text(alphabet="abcdef0123456789", min_size=40, max_size=40))
def test_required_store_does_not_accept_a_locally_present_commit(sha: str) -> None:
    deferred = _module("cairnwork.deferred_tests")
    store = SimpleNamespace(required=True, has=lambda _sha: False)
    with (
        mock.patch.object(deferred, "run_git", return_value=""),
        mock.patch.object(deferred, "commit_present", return_value=True, create=True),
    ):
        with pytest.raises(Exception) as caught:
            deferred.ensure_test_commit(Path("/repo"), sha, store)
    assert getattr(caught.value, "code", None) == "TEST_COMMIT_NOT_IMPORTED"


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(
    base=st.one_of(
        st.builds("--output={}".format, st.text(alphabet="abc/._", min_size=1)),
        st.builds("-{}".format, st.text(alphabet="abc -", min_size=1)),
    )
)
@pytest.mark.xfail(
    strict=True,
    reason="cairnwork#2123: runtime_source._changed 未驗證 base_commit（runtime_source.py:242）",
)
def test_runtime_diff_never_lets_a_ref_act_as_a_git_option(base: str) -> None:
    result, seen = _runtime_call(base)
    if result:
        assert "RUNTIME_RECORD_UNAVAILABLE" in result
        return
    assert seen, "no refusal and no git call: the ref was neither refused nor diffed"
    for args in seen:
        revs = args[args.index("-z") + 1 : args.index("--")]
        assert revs == (base, "candidate"), args
        assert not any(arg.startswith("-") for arg in revs), args


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(
    base=st.builds(
        "{} {}\n{}".format, st.text(alphabet="ab", min_size=1), st.just("b"), st.text(alphabet="c")
    )
)
def test_runtime_diff_keeps_a_spaced_ref_one_positional_argument(base: str) -> None:
    result, seen = _runtime_call(base)
    if result:
        assert "RUNTIME_RECORD_UNAVAILABLE" in result
        return
    assert seen
    for args in seen:
        revs = args[args.index("-z") + 1 : args.index("--")]
        assert revs == (base, "candidate"), args

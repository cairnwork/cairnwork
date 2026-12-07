"""F15 — 讀取失敗必須 fail-closed，回報真實原因，不得當成空內容或不存在。

commit: test_<名稱>（每個在自己的 parent 紅、main 綠）
284e2038a4: runtime_diff_failure_never_means_no_changed_files
02134583ba: intake_directory_probe_reports_oserror
f07c65a288: intake_ledger_probe_reports_oserror
275e340849: conftest_plugin_binding_is_unreadable
6f216649f0: unreachable_symlink_target_permission_error_refuses
53d890fcae: attached_deferred_error_names_the_cause
430475d844: publish_git_never_lets_a_partial_clone_fetch_lazily
318363d200: symlink_above_test_root_is_untargetable
ac8c71bc6e: git_config_enumeration_failure_refuses
54fd663560: existing_base_conftest_read_error_is_not_absence
28e3407630: deferred_base_read_error_is_not_a_new_file
b46293a2ad: git_exposure_query_failure_is_not_absence
063817d9f0: foreign_allow_line_is_not_a_denial
00719a04e2: malformed_pidpath_output_is_unknown
017debfccc: failed_issue_request_read_error_is_named
28268778fd: new_task_directory_refusal_explains_the_actual_cause
9c55abbec5: required_store_does_not_accept_a_locally_present_commit
INEXPRESSIBLE（C^ 無可呼叫入口或無法穩定重現）:
cb8a9f212c 只在 Python 3.11 tokenizer 發作；b3a2eaaa59 C^ 無 --verifier-account；
0e559b77d0 C^ 無 commit_present、需真 git/store；dfb4df8c56 C^ check_overlay 無此分支；
c74a48f6ca _SizeGuard 私有 thread 需競態控制；01f7f1b9de C^ 無 plugin/hook scanner；
e64f7ef0f5 settle 需 ledger 與 FakeGitHub。

測試由既有模組入口呼叫；PROP_PARENT_MODE=1 僅在目標模組／符號確實不存在時允許 skip。
"""

from __future__ import annotations

import ast
import errno
import importlib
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


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_intake_directory_probe_reports_oserror(reason: str) -> None:
    intake = _module("cairnwork.intake")
    refused = _symbol(_module("cairnwork.intake_request"), "IntakeRefused")
    path = Path("/virtual/f15-state")
    original = os.stat

    def unreadable(target: Any, *args: Any, **kwargs: Any) -> os.stat_result:
        if Path(target) == path:
            raise PermissionError(errno.EACCES, reason, str(path))
        return original(target, *args, **kwargs)

    with mock.patch("os.stat", side_effect=unreadable):
        caught = _raised(lambda: _symbol(intake.Intake, "in_flight")(SimpleNamespace(state=path)),
                         refused)  # fmt: skip
    assert caught.code == "BAD_STATE"
    assert reason in caught.detail


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_intake_ledger_probe_reports_oserror(reason: str) -> None:
    intake = _module("cairnwork.intake")
    refused = _symbol(_module("cairnwork.intake_request"), "IntakeRefused")
    with tempfile.TemporaryDirectory() as directory:
        state = Path(directory)
        ledger_path = state / "ownership.sqlite"
        original = os.stat

        def unreadable(target: Any, *args: Any, **kwargs: Any) -> os.stat_result:
            if Path(target) == ledger_path:
                raise PermissionError(errno.EACCES, reason, str(ledger_path))
            return original(target, *args, **kwargs)

        with mock.patch("os.stat", side_effect=unreadable):
            caught = _raised(
                lambda: _symbol(intake.Intake, "in_flight")(SimpleNamespace(state=state)), refused
            )
    assert caught.code == "BAD_STATE"
    assert reason in caught.detail


def test_unreachable_symlink_target_permission_error_refuses() -> None:
    inner = _module("cairnwork_sandbox.bwrap_inner")
    sandbox_error = _symbol(inner, "SandboxError")
    with tempfile.TemporaryDirectory() as directory:
        base_dir = Path(directory).resolve()  # macOS /var is a symlink to /private/var
        root = base_dir / "out"
        credentials = base_dir / "home" / ".aws"
        target = root / "locked" / "token"
        target.parent.mkdir(parents=True, mode=0o700)
        target.write_text("secret\n")
        credentials.mkdir(parents=True)
        link = credentials / "token"
        link.symlink_to(target)
        target.parent.chmod(0)
        try:
            if os.access(target, os.F_OK):
                pytest.skip("running as root; root can stat through a mode-0 directory")
            with pytest.raises(sandbox_error, match="cannot be checked"):
                inner.inner_link_masks([str(credentials)], False, [], lambda _path: [], [str(root)])
        finally:
            target.parent.chmod(0o700)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(suffix=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8))
def test_runtime_diff_failure_never_means_no_changed_files(suffix: str) -> None:
    runtime = _module("cairnwork.runtime_source")
    refusal = _symbol(runtime, "refusal")
    failure = OSError(f"git unavailable {suffix}")
    with tempfile.TemporaryDirectory() as directory:
        task = SimpleNamespace(repo=Path(directory), base_commit="base")
        with mock.patch.object(runtime, "run_git_bytes", side_effect=failure):
            result = refusal("", [], task, "candidate", (), SimpleNamespace(failure_evidence=[]))
    assert "RUNTIME_RECORD_UNAVAILABLE" in result
    assert "git diff failed" in result


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(alias=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=10))
def test_conftest_plugin_binding_is_unreadable(alias: str) -> None:
    reach = _module("cairnwork.conftest_reach")
    entry = _symbol(reach, "reached_change")
    tree = ast.parse(f"import m{alias} as pytest_plugins")
    result = entry("tests/conftest.py", tree, frozenset(), frozenset(), lambda _path: tree)
    assert "unreadable" in result


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(name=st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8))
def test_attached_deferred_error_names_the_cause(name: str) -> None:
    attached = _module("cairnwork.deferred_attached")
    entry = _symbol(attached, "refuse_attached")
    rejected = _symbol(_module("cairnwork.deferred_overlay"), "TestCommitRejected")
    changed = ast.parse(f"test_case = m{name}.__self__.eval('lambda: 1')")
    old = ast.parse("")
    with pytest.raises(rejected) as caught:
        entry("tests/test_sample.py", changed, old)
    assert caught.value.code == "DEFERRED_TESTS_UNREADABLE"
    assert "Define it as def test_" in str(caught.value)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(message=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_git_config_enumeration_failure_refuses(message: str) -> None:
    gitcmd = _module("cairnwork.gitcmd")
    entry = _symbol(gitcmd, "config_execution_off")
    failed = SimpleNamespace(returncode=2, stdout=b"", stderr=message.encode())
    with mock.patch.object(gitcmd.subprocess, "run", return_value=failed):
        with pytest.raises(_symbol(gitcmd, "GitCommandError")) as caught:
            entry("/repo", {})
    assert "refusing to run git" in str(caught.value)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_existing_base_conftest_read_error_is_not_absence(reason: str) -> None:
    checker = _module("cairnwork.conftest_check")
    path = "tests/conftest.py"
    error = _symbol(_module("cairnwork.gitcmd"), "GitCommandError")(reason)
    with (
        mock.patch.object(checker, "run_git", side_effect=error),
        mock.patch.object(checker, "_tree_files", return_value=frozenset({path})),
    ):
        with pytest.raises(Exception) as caught:
            checker._parse(Path("/repo"), f"base:{path}", path, present=False)
    assert getattr(caught.value, "code", None) == "TEST_COMMIT_UNREADABLE"
    assert reason in str(caught.value)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(reason=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_deferred_base_read_error_is_not_a_new_file(reason: str) -> None:
    deferred = _module("cairnwork.deferred_tests")
    rejected = _symbol(_module("cairnwork.deferred_overlay"), "TestCommitRejected")
    path = "tests/test_sample.py"
    git_error = _symbol(_module("cairnwork.gitcmd"), "GitCommandError")

    def git_read(_repo: Path, *args: str) -> str:
        if args[:2] == ("show", f"base:{path}"):
            raise git_error(reason)
        if args[:3] == ("ls-tree", "--name-only", "base"):
            return path
        return "def test_candidate():\n    pass\n"

    with (
        mock.patch.object(deferred, "local_names", return_value=frozenset()),
        mock.patch.object(deferred, "_test_functions", return_value={}),
        mock.patch.object(deferred, "test_functions", return_value=({}, frozenset())),
        mock.patch.object(deferred, "hidden_tests", return_value=frozenset()),
        mock.patch.object(deferred.deferred_attached, "refuse_attached"),
        mock.patch.object(deferred, "run_git", side_effect=git_read),
    ):
        with pytest.raises(rejected) as caught:
            deferred.new_tests(Path("/repo"), "base", "head", (path,))
    assert caught.value.code == "TEST_COMMIT_UNREADABLE"
    assert reason in str(caught.value)


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
@given(diagnostic=st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789 _-", min_size=1))
def test_git_exposure_query_failure_is_not_absence(diagnostic: str) -> None:
    deferred = _module("cairnwork.deferred_tests")
    rejected = _symbol(_module("cairnwork.deferred_overlay"), "TestCommitRejected")
    git_error = _symbol(_module("cairnwork.gitcmd"), "GitCommandError")
    with mock.patch.object(deferred, "run_git", side_effect=git_error(diagnostic)):
        with pytest.raises(rejected) as caught:
            deferred.never_seen(Path("/repo"), "1" * 40)
    assert caught.value.code == "TEST_COMMIT_EXPOSURE_UNKNOWN"
    assert "git could not answer" in str(caught.value)

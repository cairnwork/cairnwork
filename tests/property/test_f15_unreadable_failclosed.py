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
import json
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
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


def _raised(call: Any, expected: type[BaseException]) -> BaseException:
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

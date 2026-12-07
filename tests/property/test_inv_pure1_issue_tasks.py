# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-029..PUR-038; src/cairnwork/issue_task.py:80-310
import json

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import issue_task


def _body(data):
    return "```eia-task\n" + json.dumps(data) + "\n```"


@given(st.text(max_size=30))
def test_pur_029_task_block_count_and_newlines(value):
    """PUR-029: 區塊數非 1 拒絕，成功輸出沒有 CRLF；issue_task.py:80-88"""
    body = "```eia-task\r\n" + value + "\r\n```"
    result = issue_task.task_block_text(body)
    assert "\r\n" not in result
    for bad in ("", body + "\n" + body):
        try:
            issue_task.task_block_text(bad)
        except issue_task.IssueRefused as exc:
            assert exc.code == "TASK_BLOCK_REQUIRED"
        else:
            raise AssertionError("incorrect block count accepted")


@given(st.text(alphabet="abc", min_size=1, max_size=30))
def test_pur_030_block_hash_normalizes_crlf_and_tracks_change(summary):
    """PUR-030: CRLF/LF 區塊 hash 相同且內容改動令 hash 改變；issue_task.py:88-93"""
    body = _body({"x": summary})
    crlf = body.replace("\n", "\r\n")
    assert issue_task.task_block_sha256(body) == issue_task.task_block_sha256(crlf)
    assert issue_task.task_block_sha256(body) != issue_task.task_block_sha256(
        _body({"x": summary + "x"})
    )


def test_pur_031_successful_task_files_are_safe_and_unique():
    """PUR-031: 成功 parse 的 allowed_files 數量 1..10、互異且逐條未被拒；issue_task.py:109-115"""
    data = dict(
        difficulty="easy",
        allowed_files=["src/a.py"],
        verification=["python3 -m pytest tests/test_a.py"],
        capability_ids=["x"],
    )
    task = issue_task.parse_task_block(_body(data))
    assert 1 <= len(task.allowed_files) <= 10 and len(set(task.allowed_files)) == len(
        task.allowed_files
    )
    assert all(issue_task.path_refusal(p) is None for p in task.allowed_files)


def test_pur_032_task_constraints_reject_invalid_values():
    """PUR-032: difficulty、verification 數量與未知鍵必受限制；issue_task.py:103-120"""
    base = dict(
        difficulty="easy",
        allowed_files=["src/a.py"],
        verification=["python3 -m pytest tests/test_a.py"],
        capability_ids=["x"],
    )
    for change in ({"difficulty": "hard"}, {"verification": []}, {"unknown": 1}):
        data = base | change
        try:
            issue_task.parse_task_block(_body(data))
        except issue_task.IssueRefused:
            pass
        else:
            raise AssertionError(f"invalid task accepted: {change}")


@given(st.text(alphabet="abc  \n", max_size=500))
def test_pur_033_summary_is_compact_and_commit_is_valid(summary):
    """PUR-033: summary 壓縮空白並限 400 字，test_commit 非空須為 40 位小寫 hex；issue_task.py:128-135"""
    data = dict(
        difficulty="easy",
        allowed_files=["src/a.py"],
        verification=["python3 -m pytest tests/test_a.py"],
        capability_ids=["x"],
        summary=summary,
    )
    task = issue_task.parse_task_block(_body(data))
    assert task.summary == " ".join(summary.split())[:400]
    bad = data | {"test_commit": "not-a-commit"}
    try:
        issue_task.parse_task_block(_body(bad))
    except issue_task.IssueRefused:
        pass
    else:
        raise AssertionError("invalid test_commit accepted")


@given(st.sampled_from(["tests/test_a.py", "tests/test_a.py::test_x"]))
def test_pur_034_pytest_argv_has_only_allowed_targets(target):
    """PUR-034: pytest_argv 成功形狀固定且 targets 均符合 test_target；issue_task.py:296-310"""
    result = issue_task.pytest_argv(f"python3 -m pytest {target}")
    assert result[:4] == ("python3", "-m", "pytest", "-q") and result[4:] == (target,)
    for command in ("python3 -m pytest -x tests/test_a.py", "python3 -m pytest"):
        try:
            issue_task.pytest_argv(command)
        except issue_task.IssueRefused:
            pass
        else:
            raise AssertionError("unsupported pytest argv accepted")


@given(st.sampled_from(["tests/test_a.py", "tests/test_a.py::test_x"]))
def test_pur_035_pytest_argv_is_idempotent(target):
    """PUR-035: 輸出以空白串回再解析得到相同 argv；issue_task.py:310"""
    argv = issue_task.pytest_argv(f"python3 -m pytest {target}")
    assert issue_task.pytest_argv(" ".join(argv)) == argv


def test_pur_036_case_rejects_controls_and_brackets():
    """PUR-036: test_target case 含控制/格式字元或方括號時不匹配；issue_task.py:195-200"""
    match = issue_task.test_target(("tests",))
    for target in (
        "tests/test_a.py::f[\x00]",
        "tests/test_a.py::f[\u200b]",
        "tests/test_a.py::f[a[b]",
    ):
        assert not match.fullmatch(target)


@given(st.sampled_from(["tests", "pkg/tests", "test", "a/b/test"]))
def test_pur_037_test_roots_are_valid_and_unique(root):
    """PUR-037: 成功 roots 為 1..8 條互異、末段 tests/test 且未保護；issue_task.py:244-257"""
    assert issue_task.check_test_roots([root]) == (root,)
    for invalid in ([], [root, root], ["src"]):
        try:
            issue_task.check_test_roots(invalid)
        except ValueError:
            pass
        else:
            raise AssertionError("invalid test roots accepted")


def test_pur_038_import_paths_are_bounded_and_outside_test_roots():
    """PUR-038: import paths 互異且最多 8 條、非保護；verify import path 不可在 test root；issue_task.py:260-283"""
    assert issue_task.check_import_paths(["src", "lib"]) == ("src", "lib")
    assert issue_task.check_import_paths([]) == ()
    try:
        issue_task.check_verify_import_paths(["Tests/helpers"], ("tests",))
    except ValueError:
        pass
    else:
        raise AssertionError("import path inside test root accepted")

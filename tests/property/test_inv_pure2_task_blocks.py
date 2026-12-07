# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-029 src/cairnwork/issue_task.py:80-88; PUR-030 src/cairnwork/issue_task.py:88-93; PUR-031 src/cairnwork/issue_task.py:109-115; PUR-032 src/cairnwork/issue_task.py:103-120; PUR-033 src/cairnwork/issue_task.py:128-135
import json

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.issue_task import IssueRefused, parse_task_block, task_block_sha256, task_block_text


def _body(payload, newline="\n"):
    return f"```eia-task{newline}{json.dumps(payload)}{newline}```"


def _payload(**overrides):
    return {
        "difficulty": "easy",
        "allowed_files": ["src/module.py"],
        "verification": ["python3 -m pytest -q tests/test_module.py"],
        "capability_ids": ["core"],
        "summary": "ok",
        **overrides,
    }


@given(
    st.sampled_from(
        [
            "",
            "no task",
            "```eia-task\r\n{}\r\n```",
            "```eia-task\n{}\n```\n```eia-task\n{}\n```",
            "```eia-task\n{}\n```\n```other-contract\nx\n```\n```eia-task\n{}\n```",
        ]
    )
)
def test_pur_029_task_block_requires_exactly_one_and_normalizes_crlf(body):
    """PUR-029: non-single block count refuses and successful extraction has no CRLF; issue_task.py:80-88."""
    if body == "```eia-task\n{}\n```\n```other-contract\nx\n```\n```eia-task\n{}\n```":
        with pytest.raises(IssueRefused):
            task_block_text(body)
    elif body.count("```eia-task") != 1:
        with pytest.raises(IssueRefused):
            task_block_text(body)
    else:
        assert "\r\n" not in task_block_text(body)


@given(st.text(alphabet="abc XYZ", min_size=1, max_size=40))
def test_pur_030_task_hash_canonicalizes_newlines_and_tracks_content(summary):
    """PUR-030: CRLF/LF block hashes agree and a one-character change changes hash; issue_task.py:88-93."""
    payload = _payload(summary=summary)
    lf = _body(payload)
    crlf = lf.replace("\n", "\r\n")
    changed = _body(_payload(summary=summary + "!"))
    assert task_block_sha256(lf) == task_block_sha256(crlf)
    assert task_block_sha256(lf) != task_block_sha256(changed)


@given(
    st.lists(
        st.text(alphabet="abcXYZ012_-", min_size=1, max_size=10),
        min_size=1,
        max_size=10,
        unique=True,
    )
)
def test_pur_031_parsed_allowed_files_are_unique_and_accepted(paths):
    """PUR-031: accepted task files are 1–10 unique paths that pass path_refusal; issue_task.py:109-115."""
    paths = [f"src/p{p}.py" for p in paths]
    task = parse_task_block(_body(_payload(allowed_files=paths)))
    from cairnwork.issue_task import path_refusal

    assert all(path_refusal(p) is None for p in task.allowed_files)
    assert 1 <= len(task.allowed_files) <= 10
    assert len(set(task.allowed_files)) == len(task.allowed_files)


@given(st.sampled_from(["easy", "medium", "hard"]), st.integers(min_value=0, max_value=9))
def test_pur_032_difficulty_and_verification_cardinality_are_enforced(difficulty, count):
    """PUR-032: difficulty, verification count and unknown keys are restricted; issue_task.py:103-120."""
    payload = _payload(
        difficulty=difficulty, verification=["python3 -m pytest tests/test_module.py"] * count
    )
    valid = difficulty in {"easy", "medium"} and 1 <= count <= 8
    if valid:
        assert parse_task_block(_body(payload)).difficulty == difficulty
    else:
        with pytest.raises(IssueRefused):
            parse_task_block(_body(payload))
    with pytest.raises(IssueRefused):
        parse_task_block(_body(_payload(unrecognized="no")))


@given(
    st.text(alphabet="ab  \n", max_size=500), st.sampled_from(["", "a" * 40, "A" * 40, "z" * 39])
)
def test_pur_033_summary_is_compacted_bounded_and_commit_is_full_lower_hex(summary, commit):
    """PUR-033: summary compacts whitespace to 400 chars and nonempty commit is 40 lowercase hex; issue_task.py:128-135."""
    payload = _payload(summary=summary, test_commit=commit)
    if commit and commit != "a" * 40:
        with pytest.raises(IssueRefused):
            parse_task_block(_body(payload))
        return
    result = parse_task_block(_body(payload))
    assert len(result.summary) <= 400 and result.summary == " ".join(summary.split())[:400]
    if result.test_commit:
        assert len(result.test_commit) == 40 and result.test_commit == result.test_commit.lower()

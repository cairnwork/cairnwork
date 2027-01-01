"""Line-end hardening of the first security review (4e82b5fd7f, #13): a value that only matches a
pattern up to a trailing newline is refused.

This revision's conftest has autouse fixtures that import modules the old parent does not have, so
they are replaced by no-ops for this module; nothing here runs a verifier or makes a task.
"""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _a_verifier_python_the_gate_can_probe():
    return None


@pytest.fixture(autouse=True)
def _no_origin_in_test_repos():
    return None


@pytest.fixture(autouse=True)
def _configure_task_origin_from_test_fixture():
    return None


@pytest.mark.parametrize("target", ["tests/test_a.py", "tests/unit/test_a.py::test_x"])
def test_a_verifier_target_with_a_trailing_newline_is_refused(target):
    from cairnwork.verifiers import VerifierRejected, parse_verifier

    argv = ["python3", "-m", "pytest", "-q"]
    assert parse_verifier("v", [*argv, target])  # control: the clean target is accepted
    try:
        parse_verifier("v", [*argv, target + "\n"])
        got = "accepted"
    except VerifierRejected:
        got = "refused"
    assert got == "refused"


@pytest.mark.parametrize("which", ["base_commit", "candidate_commit"])
def test_a_commit_id_with_a_trailing_newline_is_refused_as_not_an_id(tmp_path, which):
    from cairnwork.changeset import ChangeSetError, read_change_set

    ids = {"base_commit": "a" * 40, "candidate_commit": "b" * 40}
    ids[which] += "\n"
    with pytest.raises(ChangeSetError) as caught:
        read_change_set(Path(tmp_path), ids["base_commit"], ids["candidate_commit"])
    assert f"{which} must be a 40-hex commit id" in str(caught.value)


@pytest.mark.parametrize("attempt", ["a1\n", "attempt\n"])
def test_an_attempt_id_with_a_trailing_newline_names_no_path(tmp_path, attempt):
    from cairnwork.workspace import WorkspaceError, _attempt_path

    try:
        got = f"accepted {_attempt_path(tmp_path, attempt).name!r}"
    except WorkspaceError:
        got = "refused"
    assert got == "refused"

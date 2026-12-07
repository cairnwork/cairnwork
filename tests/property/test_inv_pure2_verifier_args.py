# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-034 src/cairnwork/issue_task.py:296-310; PUR-035 src/cairnwork/issue_task.py:310; PUR-036 src/cairnwork/issue_task.py:195-200; PUR-037 src/cairnwork/issue_task.py:244-257; PUR-038 src/cairnwork/issue_task.py:260-283
import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.issue_task import (
    IssueRefused,
    check_import_paths,
    check_test_roots,
    check_verify_import_paths,
    pytest_argv,
)
from cairnwork.issue_task import (
    test_target as make_target,
)  # alias: pytest would collect "test_target"


@given(
    st.lists(
        st.text(alphabet="abcXYZ012_-", min_size=1, max_size=12),
        min_size=1,
        max_size=5,
        unique=True,
    )
)
def test_pur_034_pytest_argv_accepts_only_normalized_targets(target_parts):
    """PUR-034: successful argv is fixed prefix plus accepted nonempty targets; issue_task.py:296-310."""
    targets = [f"tests/test_{part}.py" for part in target_parts]
    argv = pytest_argv("python3 -m pytest " + " ".join(targets))
    assert argv == ("python3", "-m", "pytest", "-q", *targets)
    assert all(make_target(("tests",)).fullmatch(target) for target in argv[4:])
    with pytest.raises(IssueRefused):
        pytest_argv("python3 -m pytest -x tests/test_ok.py")


@given(st.text(alphabet="abc XYZ012_-", min_size=1, max_size=60))
def test_pur_035_pytest_argv_roundtrip_is_idempotent(case):
    """PUR-035: normalized argv roundtrips through whitespace serialization; issue_task.py:310."""
    target = f"tests/test_x.py::test_{case.replace(' ', '_')}"
    first = pytest_argv(f"python3 -m pytest -q {target}")
    assert pytest_argv(" ".join(first)) == first


@given(
    st.sampled_from(
        [
            "tests/test_x.py::test_x[bad\ncase]",
            "tests/test_x.py::test_x[bad\x1b]",
            "tests/test_x.py::test_x[bad[case]]",
            "tests/test_x.py::test_x[good case]",
        ]
    )
)
def test_pur_036_target_cases_refuse_hidden_or_bracket_characters(target):
    """PUR-036: case controls/formats and square brackets fail fullmatch; issue_task.py:195-200."""
    accepted = make_target(("tests",)).fullmatch(target)
    if "good case" in target:
        assert accepted
    else:
        assert not accepted


@given(
    st.lists(
        st.text(alphabet="abcXYZ012_-", min_size=1, max_size=10),
        min_size=1,
        max_size=8,
        unique=True,
    )
)
def test_pur_037_test_roots_accept_only_distinct_test_directories(parts):
    """PUR-037: successful roots are 1–8 distinct unprotected test directories; issue_task.py:244-257."""
    roots = [f"pkg{i}/p{part}/tests" for i, part in enumerate(parts)]
    assert check_test_roots(roots) == tuple(roots)
    with pytest.raises(ValueError):
        check_test_roots(["src"])


@given(st.lists(st.text(alphabet="abcXYZ012_-", min_size=1, max_size=10), max_size=8, unique=True))
def test_pur_038_import_path_lists_are_bounded_and_avoid_test_roots(parts):
    """PUR-038: import paths are distinct, bounded and outside test roots; issue_task.py:260-283."""
    paths = [f"src/pkg{i}/p{part}" for i, part in enumerate(parts)]
    assert check_import_paths(paths) == tuple(paths)
    with pytest.raises(ValueError):
        check_import_paths(["src", "src"])
    with pytest.raises(ValueError):
        check_verify_import_paths(["tests/helpers"], ("tests",))

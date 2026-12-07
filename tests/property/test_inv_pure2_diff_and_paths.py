# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-025 src/cairnwork/diffcheck.py:67-71; PUR-026 src/cairnwork/diffcheck.py:62-66; PUR-028 src/cairnwork/taskpaths.py:65-67
from subprocess import CalledProcessError

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.diffcheck import diff_check_detail
from cairnwork.taskpaths import _prefixes


@given(st.lists(st.integers(min_value=1, max_value=9999), min_size=1, max_size=12))
def test_pur_025_diff_check_detail_is_bounded_and_clean(lines):
    """PUR-025: detail has at most five bounded clean entries; diffcheck.py:67-71."""
    paths = tuple(f"src/f{i}.py" for i in range(len(lines)))
    output = "".join(
        f"{path}:{n}: trailing whitespace.\n" for path, n in zip(paths, lines, strict=True)
    )
    cause = CalledProcessError(1, "git", output=output.encode())
    result = diff_check_detail("base", cause, paths)
    assert result.startswith("base; rule=git-diff-check; ")
    assert result.count("trailing whitespace") <= 5
    assert all(ch.isprintable() for ch in result)
    assert all(len(part) <= 120 for part in result.split("; ")[2:7])


@given(
    st.sampled_from(
        [
            "src/a.py:1: trailing whitespace.\n",
            "elsewhere.py:2: trailing whitespace.\n",
            "src/a.py:3: forged kind.\n",
        ]
    )
)
def test_pur_026_diff_check_ignores_unlisted_and_unknown_findings(line):
    """PUR-026: only listed paths with known finding kinds appear; diffcheck.py:62-66."""
    result = diff_check_detail(
        "base", CalledProcessError(1, "git", output=line.encode()), ("src/a.py",)
    )
    if line.startswith("src/a.py") and "trailing whitespace" in line:
        assert "src/a.py:1: trailing whitespace." in result
    else:
        assert result == "base"


@given(st.lists(st.text(alphabet="abcXYZ012_-", min_size=1, max_size=12), min_size=1, max_size=8))
def test_pur_028_prefixes_are_each_path_ancestor(parts):
    """PUR-028: prefixes match segment count and form an extending chain; taskpaths.py:65-67."""
    path = "/".join(parts)
    got = _prefixes(path)
    assert len(got) == len(parts)
    assert got[0] == parts[0] and got[-1] == path
    assert all(got[i + 1].startswith(got[i] + "/") for i in range(len(got) - 1))

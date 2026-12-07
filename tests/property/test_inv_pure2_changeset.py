# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-024 src/cairnwork/changeset.py:152-158; PUR-027 src/cairnwork/treecompare.py:45-46
import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork.changeset import _parse_raw
from cairnwork.gitcmd import GitCommandError
from cairnwork.treecompare import tree_differences

ZERO = "0" * 40
OID = "a" * 40


@given(st.text(alphabet="abc/._", min_size=1), st.booleans())
def test_pur_024_parsed_records_sort_and_map_zero_fields(path, trailing_nul):
    """PUR-024: records sort by path and zero oid/mode plus add/delete sides map to None; changeset.py:152-158."""
    raw = "\0".join(
        [
            f":100644 100644 {OID} {OID} M",
            "z.py",
            f":000000 100644 {ZERO} {OID} A",
            path,
            f":100644 000000 {OID} {ZERO} D",
            "x.py",
        ]
    ) + ("\0" if trailing_nul else "")
    parsed = _parse_raw(raw)
    assert [entry.path for entry in parsed] == sorted(entry.path for entry in parsed)
    add = next(entry for entry in parsed if entry.change_type == "ADD")
    delete = next(entry for entry in parsed if entry.change_type == "DELETE")
    assert add.before_oid is None and add.before_mode is None and add.after_oid == OID
    assert delete.after_oid is None and delete.after_mode is None and delete.before_oid == OID


@given(
    commit=st.text(alphabet="0123456789abcdefABCDEF-^/", min_size=0, max_size=80).filter(
        lambda s: not (len(s) in (40, 64) and all(ch in "0123456789abcdef" for ch in s))
    )
)
def test_pur_027_tree_compare_rejects_non_full_lower_hex_before_git(commit, tmp_path):
    """PUR-027: non-40/64 lowercase hex commits raise GitCommandError; treecompare.py:45-46."""
    with pytest.raises(GitCommandError):
        tree_differences(tmp_path, commit, tmp_path)

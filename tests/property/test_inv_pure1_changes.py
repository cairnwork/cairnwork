# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-020..PUR-028; src/cairnwork/receipt_binding.py:12-22, changeset.py:60-158, diffcheck.py:62-71, treecompare.py:45-46, taskpaths.py:65-67
import subprocess

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import changeset, diffcheck, receipt_binding, taskpaths, treecompare


@given(st.one_of(st.none(), st.lists(st.integers())))
def test_pur_020_non_dict_change_set_does_not_match(value):
    """PUR-020: request_matches 對非 dict change_set 回 False；receipt_binding.py:12-22"""
    change = changeset.GitChangeSet("a", "b", "c", "d", ())
    assert not receipt_binding.request_matches({"change_set": value}, change)


def test_pur_021_paths_and_deleted_paths_are_sorted_subset():
    """PUR-021: paths/deleted_paths 排序且刪除路徑屬於 paths；changeset.py:66-72"""
    entries = tuple(
        changeset.ManifestEntry(p, kind, None, None, None, None)
        for p, kind in [("z", "DELETE"), ("a", "ADD"), ("b", "MODIFY")]
    )
    change = changeset.GitChangeSet("a", "b", "c", "d", entries)
    assert change.paths == sorted(change.paths)
    assert change.deleted_paths == sorted(change.deleted_paths)
    assert set(change.deleted_paths) <= set(change.paths)


@given(st.booleans(), st.text(alphabet="0123456789abcdef", min_size=40, max_size=40))
def test_pur_022_target_revision_prefix(tree_target, revision):
    """PUR-022: target_revision 依 tree_target 選 git-tree 或 git-commit；changeset.py:60-64"""
    change = changeset.GitChangeSet("a", revision, "b", revision, (), tree_target)
    assert change.target_revision == (
        f"git-tree:{revision}" if tree_target else f"git-commit:{revision}"
    )


@given(st.sampled_from(["bad", ":000000 100644 a b X\0x\0", ":000000 100644 a b A\0"]))
def test_pur_023_parse_raw_malformed_rows_fail_closed(raw):
    """PUR-023: 欄位數奇數或未知狀態碼拋 ChangeSetError；changeset.py:140-146"""
    try:
        changeset._parse_raw(raw)
    except changeset.ChangeSetError:
        return
    raise AssertionError("malformed raw diff accepted")


@given(st.sampled_from(["A", "M", "D", "T"]))
def test_pur_024_parse_raw_sorts_and_maps_zero_values(status):
    """PUR-024: _parse_raw 排序、ZERO 轉 None 且 ADD/DELETE 端點為空；changeset.py:152-158"""
    old, new = (
        ("0" * 40, "1" * 40)
        if status in {"A", "T"}
        else ("1" * 40, "0" * 40)
        if status == "D"
        else ("1" * 40, "2" * 40)
    )
    raw = f":000000 100644 {old} {new} {status}\0z\0:100644 100644 1 2 M\0a\0"
    entries = changeset._parse_raw(raw)
    assert [e.path for e in entries] == ["a", "z"]
    z = entries[1]
    if status == "A":
        assert z.before_oid is None
    if status == "D":
        assert z.after_oid is None


@given(st.text(max_size=30))
def test_pur_025_diff_check_detail_is_bounded_and_clean(base):
    """PUR-025: diff_check_detail 至多 5 筆、每筆至多 120 字且無 hidden；diffcheck.py:67-71"""
    lines = "".join(f"f{i}:1: trailing whitespace.\n" for i in range(9))
    cause = subprocess.CalledProcessError(1, "git", output=lines.encode())
    result = diffcheck.diff_check_detail(base, cause, [f"f{i}" for i in range(9)])
    assert result.count(":1: trailing whitespace.") <= 5
    if "rule=git-diff-check" not in result:
        assert result == base
    else:
        # 陳述修正：base 原樣保留（可含任意字元）；只有附加的 rule/entries 段需乾淨、有界。
        extra = result[len(base) :]
        assert result.startswith(base)
        assert all(not __import__("unicodedata").category(c).startswith("C") for c in extra)
        assert all(len(e) <= 120 for e in extra.split("; ")[2:])


def test_pur_026_diff_check_filters_paths_and_kinds():
    """PUR-026: 只報 paths 內且 kind 已知的行；diffcheck.py:62-66"""
    raw = b"ok:1: trailing whitespace.\nother:2: trailing whitespace.\nok:3: forged.\n"
    result = diffcheck.diff_check_detail(
        "base", subprocess.CalledProcessError(1, "git", output=raw), ["ok"]
    )
    assert "ok:1" in result and "other" not in result and "forged" not in result


@given(st.text(alphabet="ghijklmnopqrstuvwxyz", min_size=1, max_size=20))
def test_pur_027_tree_differences_reject_revision_syntax(commit):
    """PUR-027: 非 40/64 位小寫 hex commit 一律拋 GitCommandError；treecompare.py:45-46"""
    try:
        treecompare.tree_differences(None, commit, None)
    except Exception as exc:
        assert isinstance(exc, treecompare.GitCommandError)
    else:
        raise AssertionError("invalid commit accepted")


@given(st.lists(st.text(alphabet="abc", min_size=1, max_size=8), min_size=1, max_size=8))
def test_pur_028_prefixes_are_successive_path_segments(parts):
    """PUR-028: _prefixes 項目數等於段數且逐段延伸至完整路徑；taskpaths.py:65-67"""
    path = "/".join(parts)
    prefixes = taskpaths._prefixes(path)
    assert len(prefixes) == len(parts) and prefixes[-1] == path
    assert all(prefixes[i].startswith(prefixes[i - 1] + "/") for i in range(1, len(prefixes)))

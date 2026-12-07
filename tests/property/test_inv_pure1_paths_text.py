# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: PUR-001..PUR-019; src/cairnwork/protected_paths.py:87-132, name_keys.py:13-26, textclean.py:15-56, node_ids.py:31-97
import unicodedata
from ast import literal_eval

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import name_keys, node_ids, protected_paths, textclean
from cairnwork_protocol.ids import MAX_ID_BYTES


@given(st.one_of(st.none(), st.integers(), st.lists(st.integers())))
def test_pur_001_non_string_paths_refuse(value):
    """PUR-001: path_refusal 對非 str 輸入一律回 TASK_ALLOWED_FILES_INVALID，不拋例外；protected_paths.py:87"""
    assert protected_paths.path_refusal(value)[0] == "TASK_ALLOWED_FILES_INVALID"


@given(st.text(min_size=1, max_size=80))
def test_pur_002_accepted_paths_have_safe_segments(path):
    """PUR-002: path_refusal 回 None 時路徑必為 SAFE_PATH、不含 '..' 與隱藏段；protected_paths.py:96-99"""
    if protected_paths.path_refusal(path) is None:
        assert protected_paths.SAFE_PATH.fullmatch(path)
        assert all(p != ".." for p in path.split("/"))
        assert all(not p.startswith(".") for p in path.split("/") if p != ".gitignore")


@given(st.text(alphabet="abc/", min_size=MAX_ID_BYTES + 1, max_size=MAX_ID_BYTES + 30))
def test_pur_003_oversized_paths_refuse(path):
    """PUR-003: 長度超過 MAX_ID_BYTES 的路徑一律被拒；protected_paths.py:89"""
    assert protected_paths.path_refusal(path) is not None


def test_pur_004_protected_match_precedes_path_invalidity():
    """PUR-004: is_protected 為真時理由必為 PROTECTED 而非 INVALID；protected_paths.py:91"""
    assert protected_paths.path_refusal(".github/../bad")[0] == "TASK_ALLOWED_FILES_PROTECTED"


@given(st.sampled_from([".github/workflows/a.yml", "src/cairnwork/a.py", "AGENTS.md"]))
def test_pur_005_protection_is_case_insensitive(path):
    """PUR-005: is_protected 大小寫不敏感；protected_paths.py:106"""
    assert protected_paths.is_protected(path) == protected_paths.is_protected(path.upper())


@given(st.text(alphabet="abc/._-", min_size=1, max_size=80))
def test_pur_006_protected_note_empty_exactly_when_unprotected(path):
    """PUR-006: protected_note 為空字串 iff 路徑不受保護；protected_paths.py:125-130"""
    assert bool(protected_paths.protected_note(path)) == protected_paths.is_protected(path)


def test_pur_007_protected_note_is_bounded_printable_and_delimiter_safe():
    """PUR-007: protected_note 無命令分隔符且路徑片段可印 ASCII、至多 200 字；protected_paths.py:131-132"""
    note = protected_paths.protected_note(".github/" + "x" * 500 + "::##[\n")
    shown = note.split(": protected by", 1)[0]
    assert "::" not in note and "##[" not in note
    assert len(shown) <= 200 and shown.isascii() and shown.isprintable()


@given(st.text(max_size=40), st.text(max_size=40))
def test_pur_008_same_name_is_symmetric_and_reflexive(a, b):
    """PUR-008: same_name 對稱且自反；name_keys.py:13-15"""
    assert name_keys.same_name(a, b) == name_keys.same_name(b, a)
    assert name_keys.same_name(a, a)


@given(st.text(alphabet="abcXYZ", min_size=1, max_size=30))
def test_pur_009_same_name_matches_case_and_normalization_variants(value):
    """PUR-009: same_name 對 casefold 與 NFC/NFD 變體為真；name_keys.py:1-6"""
    composed = "é" + value
    assert name_keys.same_name(composed, composed.swapcase())
    assert name_keys.same_name(
        unicodedata.normalize("NFC", composed), unicodedata.normalize("NFD", composed)
    )


@given(st.lists(st.text(alphabet="abc", min_size=1, max_size=5), min_size=1, max_size=5))
def test_pur_010_rest_under_roundtrips_segment_suffix(parts):
    """PUR-010: rest_under 回傳後綴段可逐段還原；name_keys.py:22-26"""
    top, rest = "/".join(parts[:-1] or parts), "/".join(parts[-1:] if len(parts) > 1 else ["z"])
    path = top + "/" + rest
    assert name_keys.rest_under(path, top) == rest
    assert name_keys.rest_under(top, top) is None


@given(st.characters())
def test_pur_011_hidden_matches_unicode_categories(ch):
    """PUR-011: is_hidden iff Unicode 類別為 C*、Zl 或 Zp；textclean.py:15-18"""
    category = unicodedata.category(ch)
    assert textclean.is_hidden(ch) == (category.startswith("C") or category in {"Zl", "Zp"})


@given(st.text())
def test_pur_012_replace_hidden_removes_and_is_idempotent(text):
    """PUR-012: replace_hidden 清除 hidden 字元且冪等；textclean.py:21-26"""
    clean = textclean.replace_hidden(text, "")
    assert all(not textclean.is_hidden(c) for c in clean)
    assert textclean.replace_hidden(clean, "") == clean


@given(st.text())
def test_pur_013_shown_quotes_and_hides_controls(text):
    """PUR-013: shown 恆以單引號包住且不含 hidden 字元；textclean.py:29-47"""
    result = textclean.shown(text)
    assert result.startswith("'") and result.endswith("'")
    assert all(not textclean.is_hidden(c) for c in result)


@given(st.text())
def test_pur_014_shown_roundtrips_visible_text(text):
    """PUR-014: shown literal_eval 往返等於原文（hidden 字元被跳脫而非移除）；textclean.py:35-46
    陳述修正：原陳述「等於移除 hidden 後的原文」錯；shown 把 hidden 轉成 \\x/\\u 跳脫，literal_eval 會還原。"""
    assert literal_eval(textclean.shown(text)) == text


@given(st.text())
def test_pur_015_log_safe_removes_log_commands_and_hidden(text):
    """PUR-015: log_safe 不含命令分隔符或 hidden 字元；textclean.py:50-56"""
    result = textclean.log_safe(text)
    assert "::" not in result and "##[" not in result
    assert all(not textclean.is_hidden(c) for c in result)


@given(st.text(max_size=100))
def test_pur_016_without_case_is_idempotent(value):
    """PUR-016: without_case 冪等；node_ids.py:31-40"""
    once = node_ids.without_case(value)
    assert node_ids.without_case(once) == once


def test_pur_017_normalise_run_ids_returns_original_on_alias_collision(tmp_path):
    """PUR-017: 轉換後 id 碰撞時 normalise_run_ids 原樣回傳；node_ids.py:82-83"""
    import os

    from cairnwork.verdict_record import Verdict

    alias = tmp_path / "alias"
    alias.symlink_to(tmp_path, target_is_directory=True)
    checkout, real = str(alias), os.path.realpath(alias)
    verdict = Verdict(
        False, {f"test.py::f[{checkout}/x]": "passed", f"test.py::f[{real}/x]": "passed"}
    )
    assert node_ids.normalise_run_ids(verdict, checkout) is verdict


@given(st.text(alphabet="abc/", min_size=1, max_size=30))
def test_pur_018_unmatched_normalise_id_is_unchanged(value):
    """PUR-018: 不含 checkout 或 placeholder 的 id 位元組不變；node_ids.py:67-70"""
    nodeid = "test.py::case[" + value + "]"
    assert node_ids._normalise_id(nodeid, ("/checkout",)) == nodeid


@given(st.text(max_size=500))
def test_pur_019_mask_paths_is_bounded_printable_and_redacted(value):
    """PUR-019: mask_paths 長度至多 200、可印且無絕對 POSIX 路徑；node_ids.py:94-97"""
    result = node_ids.mask_paths(value)
    assert len(result) <= 200 and result.isprintable()
    assert not __import__("re").search(r"(?<![A-Za-z0-9._/-])/(?:[^\s/'\"<>\]]+/)+", result)

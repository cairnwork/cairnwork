# ruff: noqa: E501, BLE001
# Sources: docs/ATTESTATION.md:144-215 (keys, offline verification), src/cairnwork_attest/{bundle,keys,verify,record}.py
import json
import os
import stat
import subprocess
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import given
from hypothesis import strategies as st

from cairnwork_attest import bundle, dsse, keys
from cairnwork_attest.keys import KeyFileError, public_key_pem
from cairnwork_attest.verify import verify_bundle

KEY = Ed25519PrivateKey.generate()
TMP = Path(tempfile.mkdtemp(prefix="inv2md-"))
PEM = TMP / "pub.pem"
PEM.write_text(public_key_pem(KEY.public_key()))
REPO = TMP / "repo"
subprocess.run(["git", "init", "-q", str(REPO)], check=True)
CAND = "a" * 40


def _run(data: bytes, name="b.json", **kw):
    p = TMP / name
    p.write_bytes(data)
    return verify_bundle(p, public_key_pem=PEM, repo=REPO, expected_candidate=CAND, **kw)


def _signed(payload: bytes) -> bytes:
    return json.dumps(dsse._sign_bytes(payload, KEY)).encode()


def test_nd_010_bundle_read_refusals_are_all_bundle_unreadable_or_malformed():
    """ND-010: 缺檔、符號連結、目錄、FIFO、超過 4 MiB 一律 BUNDLE_UNREADABLE（不卡住）；非 UTF-8、非物件、重複鍵 BUNDLE_MALFORMED；ATTESTATION.md:189-191"""

    def code(path):
        r = verify_bundle(path, public_key_pem=PEM, repo=REPO, expected_candidate=CAND)
        assert r.ok is False
        return r.code

    assert code(TMP / "missing.json") == "BUNDLE_UNREADABLE"
    real = TMP / "real.json"
    real.write_bytes(_signed(b"{}"))
    link = TMP / "link.json"
    link.unlink(missing_ok=True)
    link.symlink_to(real)
    assert code(link) == "BUNDLE_UNREADABLE"
    assert code(TMP) == "BUNDLE_UNREADABLE"
    fifo = TMP / "fifo.json"
    fifo.unlink(missing_ok=True)
    os.mkfifo(fifo)
    assert code(fifo) == "BUNDLE_UNREADABLE"
    big = TMP / "big.json"
    big.write_bytes(b" " * (bundle.MAX_BUNDLE_BYTES + 1))
    assert code(big) == "BUNDLE_UNREADABLE"
    for name, data in (
        ("nonutf.json", b"\xff\xfe{}"),
        ("arr.json", b"[1]"),
        ("dup.json", b'{"a":1,"a":2}'),
        ("nan.json", b'{"a":NaN}'),
        ("huge.json", b'{"a":1e400}'),
    ):
        p = TMP / name
        p.write_bytes(data)
        assert code(p) == "BUNDLE_MALFORMED", name
    exactly = TMP / "exact.json"
    exactly.write_bytes(b" " * bundle.MAX_BUNDLE_BYTES)
    assert (
        code(exactly) == "BUNDLE_MALFORMED"
    )  # at the cap is read, then refused as malformed (not UNREADABLE)


@given(st.binary(max_size=400))
def test_nd_011_arbitrary_bytes_never_raise_and_never_verify(data):
    """ND-011: verify_bundle 對任意位元組的 bundle 不拋例外、不回 ok；ATTESTATION.md:173-178"""
    r = _run(data)
    assert r.ok is False and isinstance(r.code, str) and r.code


json_scalars = st.one_of(st.none(), st.booleans(), st.integers(-5, 5), st.text(max_size=12))
json_vals = st.recursive(
    json_scalars,
    lambda c: st.one_of(
        st.lists(c, max_size=3), st.dictionaries(st.text(max_size=8), c, max_size=4)
    ),
    max_leaves=10,
)


@given(json_vals)
def test_nd_012_validly_signed_garbage_statement_never_raises_never_verifies(obj):
    """ND-012: 簽章有效但 Statement 內容任意時，verify_bundle 仍不拋例外、不回 ok（fail closed）；ATTESTATION.md:173-178,193-203"""
    r = _run(_signed(json.dumps(obj).encode()), name="s.json")
    assert r.ok is False and r.code != "SIGNATURE_INVALID" or r.ok is False


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":1,"a":2}',
        b'{"_type":NaN}',
        b'{"_type":Infinity}',
        b'{"_type":-Infinity}',
        b'{"_type":1e400}',
        b"\xff",
        b"[]",
        b'"x"',
    ],
)
def test_nd_013_signed_statement_strict_json_is_statement_shape(raw):
    """ND-013: 已簽 payload 若含重複鍵、NaN、Infinity、1e400、非 UTF-8、非物件，一律 STATEMENT_SHAPE；ATTESTATION.md:192（#449）"""
    r = _run(_signed(raw), name="strict.json")
    assert (r.ok, r.code) == (False, "STATEMENT_SHAPE")


@pytest.mark.parametrize("low", range(0o100))
def test_nd_014_private_key_mode_bits(tmp_path, low):
    """ND-014: 私鑰檔（擁有者可讀寫）只要 group/other 任一位元（含特殊位元以外的 64 種組合）即 KEY_PERMISSIONS_LOOSE；只剩擁有者位元才可載入；ATTESTATION.md:155-158"""
    keys.generate_keypair(tmp_path)
    p = keys.private_key_path(tmp_path)
    os.chmod(p, 0o600 | low)
    if low:
        with pytest.raises(KeyFileError) as ei:
            keys.load_private_key(tmp_path)
        assert ei.value.code == "KEY_PERMISSIONS_LOOSE"
    else:
        assert isinstance(keys.load_private_key(tmp_path), Ed25519PrivateKey)


def test_nd_015_key_creation_never_overwrites_or_follows(tmp_path):
    """ND-015: 產生金鑰以 O_EXCL|O_NOFOLLOW 0600 建檔；既有檔或符號連結一律 KEY_EXISTS，原檔位元組不變；ATTESTATION.md:146-153"""
    pub = keys.generate_keypair(tmp_path)
    p = keys.private_key_path(tmp_path)
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    before = p.read_bytes()
    with pytest.raises(KeyFileError) as ei:
        keys.generate_keypair(tmp_path)
    assert ei.value.code == "KEY_EXISTS" and p.read_bytes() == before
    assert keys.load_private_key(tmp_path).public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    ) == pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    d2 = tmp_path / "d2"
    d2.mkdir()
    target = tmp_path / "victim"
    target.write_bytes(b"keep")
    keys.private_key_path(d2).symlink_to(target)
    with pytest.raises(KeyFileError) as ei:
        keys.generate_keypair(d2)
    assert ei.value.code == "KEY_EXISTS" and target.read_bytes() == b"keep"
    with pytest.raises(KeyFileError) as ei:
        keys.load_private_key(d2)
    assert ei.value.code == "KEY_NOT_REGULAR"


def test_nd_016_missing_key_has_no_fallback(tmp_path):
    """ND-016: 沒有私鑰就是 KEY_NOT_FOUND，沒有備用鑰；ATTESTATION.md:166"""
    with pytest.raises(KeyFileError) as ei:
        keys.load_private_key(tmp_path)
    assert ei.value.code == "KEY_NOT_FOUND"
    with pytest.raises(KeyFileError) as ei:
        keys.generate_keypair(tmp_path / "nope")
    assert ei.value.code == "STATE_DIR_NOT_FOUND"


@given(st.text(max_size=80))
def test_nd_017_id_and_oid_patterns_are_fullmatch_no_trailing_newline(s):
    """ND-017: attempt/task id 與 40 hex oid 的形狀檢查不接受尾端換行（`$` 會放行 "x\\n"）；ATTESTATION.md:503；workspace.py:56,303"""
    from cairnwork import workspace
    from cairnwork_attest import on_verified

    for base in ("abc", "A1_-x", "a" * 64):
        assert workspace.ATTEMPT_ID.fullmatch(base)
        assert not workspace.ATTEMPT_ID.fullmatch(base + "\n")
        assert on_verified._ID.fullmatch(base) and not on_verified._ID.fullmatch(base + "\n")
    assert not on_verified._ID.fullmatch("a" * 65)
    assert not on_verified._OID.fullmatch("a" * 40 + "\n")
    if workspace.ATTEMPT_ID.fullmatch(s):
        assert s.isascii() and "\n" not in s and 1 <= len(s) <= 64
        assert bool(on_verified._ID.fullmatch(s)) is True

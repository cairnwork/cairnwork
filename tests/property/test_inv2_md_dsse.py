# ruff: noqa: E501, BLE001
# Sources: docs/ATTESTATION.md:100-135 (DSSE envelope), src/cairnwork_attest/dsse.py, keys.py:38-41
import base64
import hashlib
import json

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from hypothesis import given
from hypothesis import strategies as st

from cairnwork_attest import dsse
from cairnwork_attest.keys import keyid

KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key()
OTHER = Ed25519PrivateKey.generate()
B64 = lambda b: base64.b64encode(b).decode("ascii")  # noqa: E731


def _env(payload: bytes, key=KEY):
    return dsse._sign_bytes(payload, key)


@given(st.text(max_size=40), st.binary(max_size=200))
def test_nd_001_pae_is_the_dsse_v1_formula_in_bytes(ptype, payload):
    """ND-001: PAE = "DSSEv1" SP len(type) SP type SP len(payload) SP payload，長度以位元組計；ATTESTATION.md:113-115"""
    tb = ptype.encode("utf-8")
    assert (
        dsse.pae(ptype, payload)
        == b"DSSEv1 "
        + str(len(tb)).encode()
        + b" "
        + tb
        + b" "
        + str(len(payload)).encode()
        + b" "
        + payload
    )


@given(st.binary(max_size=300))
def test_nd_002_roundtrip_and_any_tamper_fails(payload):
    """ND-002: 簽章綁 payload 與 payloadType；驗證成功回傳原 payload、signature_index=0；改任何一處即失敗；ATTESTATION.md:113-118,130-136"""
    env = _env(payload)
    v = dsse.verify_envelope(env, PUB)
    assert (
        v.ok and v.payload == payload and v.signature_index == 0 and dsse.verify(env, PUB) is True
    )
    # a different payload under the same signature
    bad = dict(env, payload=B64(payload + b"x"))
    assert not dsse.verify(bad, PUB)
    # signature of a different type over the same payload (the type is bound by the signature)
    other_sig = KEY.sign(dsse.pae("application/other", payload))
    forged = dict(env, signatures=[{"keyid": keyid(PUB), "sig": B64(other_sig)}])
    assert not dsse.verify(forged, PUB)
    # signed by another key but claiming ours
    wrong = dict(
        env,
        signatures=[
            {"keyid": keyid(PUB), "sig": B64(OTHER.sign(dsse.pae(dsse.PAYLOAD_TYPE, payload)))}
        ],
    )
    assert not dsse.verify(wrong, PUB)


@given(
    st.binary(max_size=64),
    st.lists(st.sampled_from(["junk_keyid", "other_key", "bad_len", "garbage"]), max_size=6),
    st.integers(0, 6),
)
def test_nd_003_threshold_one_ignores_other_signatures(payload, junk, where):
    """ND-003: 只要一個 keyid 指向可信鑰且驗證成功的簽章即通過，其他（過期、無關、他人鑰的）簽章被忽略；signature_index 指到那一筆；ATTESTATION.md:125-129"""
    good = _env(payload)["signatures"][0]
    other_kid = keyid(OTHER.public_key())

    def mk(kind):
        if kind == "junk_keyid":
            return {"keyid": "0" * 64, "sig": "!!not base64!!"}
        if kind == "other_key":
            return {
                "keyid": other_kid,
                "sig": B64(OTHER.sign(dsse.pae(dsse.PAYLOAD_TYPE, payload))),
            }
        if kind == "bad_len":
            return {"keyid": other_kid, "sig": B64(b"\x00" * 5)}
        return {"keyid": 7, "sig": None}

    sigs = [mk(k) for k in junk]
    idx = min(where, len(sigs))
    sigs.insert(idx, good)
    v = dsse.verify_envelope(
        {"payloadType": dsse.PAYLOAD_TYPE, "payload": B64(payload), "signatures": sigs}, PUB
    )
    assert v.ok and v.signature_index == idx and v.payload == payload
    # without the good one nothing verifies
    sigs.pop(idx)
    if sigs:
        assert not dsse.verify(
            {"payloadType": dsse.PAYLOAD_TYPE, "payload": B64(payload), "signatures": sigs}, PUB
        )


@given(
    st.binary(max_size=64), st.sampled_from(["nonstr", "urlsafe", "newline", "unpadded", "space"])
)
def test_nd_004_malformed_entry_under_trusted_keyid_fails_closed(payload, kind):
    """ND-004: 可信 keyid 下的畸形簽章項即使旁邊有一筆有效簽章也一律失敗（fail closed）；ATTESTATION.md:131-132"""
    good = _env(payload)["signatures"][0]
    real = base64.b64decode(good["sig"])
    bad_sig = {
        "nonstr": 12345,
        "urlsafe": base64.urlsafe_b64encode(b"\xfb\xff\xfe" * 22).decode(),
        "newline": good["sig"] + "\n",
        "unpadded": good["sig"].rstrip("="),
        "space": " " + good["sig"],
    }[kind]
    if kind == "unpadded" and good["sig"] == good["sig"].rstrip("="):
        return  # 64 bytes always pads, so this branch cannot occur
    assert len(real) == 64
    for order in ((0, 1), (1, 0)):
        entries = [good, {"keyid": keyid(PUB), "sig": bad_sig}]
        env = {
            "payloadType": dsse.PAYLOAD_TYPE,
            "payload": B64(payload),
            "signatures": [entries[i] for i in order],
        }
        assert not dsse.verify(env, PUB)


@given(st.binary(min_size=1, max_size=60))
def test_nd_005_strict_base64_refuses_noncanonical_and_urlsafe(raw):
    """ND-005: payload 與 sig 只收標準字母表、驗證解碼、且必須是正規補位（b64encode(decode(x))==x）；ATTESTATION.md:137-142"""
    good = B64(raw)
    assert dsse._strict_b64decode(good) == raw
    # urlsafe spelling differs only if the standard one has + or /
    url = base64.urlsafe_b64encode(raw).decode()
    if url != good:
        assert dsse._strict_b64decode(url) is None
    # non-canonical trailing bits: flip the last data char within the same quartet where bits are unused
    pad = good.count("=")
    if pad:
        alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
        i = len(good) - pad - 1
        for ch in alphabet:
            cand = good[:i] + ch + good[i + 1 :]
            decoded = base64.b64decode(cand, validate=False) if True else b""
            if cand != good and decoded == raw:
                assert dsse._strict_b64decode(cand) is None
    for junk in (good + "\n", " " + good, good + "=", good.rstrip("=") if pad else good + "A"):
        r = dsse._strict_b64decode(junk)
        assert r is None or base64.b64encode(r).decode() == junk


json_scalars = st.one_of(
    st.none(), st.booleans(), st.integers(), st.floats(allow_nan=False), st.text(max_size=20)
)
json_vals = st.recursive(
    json_scalars,
    lambda c: st.one_of(
        st.lists(c, max_size=4), st.dictionaries(st.text(max_size=8), c, max_size=4)
    ),
    max_leaves=12,
)


@given(json_vals)
def test_nd_006_verify_envelope_never_raises_and_only_passes_signed(env):
    """ND-006: verify/verify_envelope 對任何 JSON 形狀的輸入都不拋例外，非簽好的信封一律 False；ATTESTATION.md:133-136,175"""
    v = dsse.verify_envelope(env, PUB)
    assert isinstance(v, dsse.Verification) and v.ok is False and v.payload is None
    assert dsse.verify(env, PUB) is False
    assert dsse.verify(env, "not a key") is False


@given(
    st.binary(max_size=64),
    st.text(min_size=1, max_size=10).filter(
        lambda k: k not in ("payloadType", "payload", "signatures")
    ),
)
def test_nd_007_extra_top_level_key_is_envelope_shape_even_if_signed(payload, extra):
    """ND-007: 信封頂層鍵嚴格限定 payloadType/payload/signatures，多一個即 ENVELOPE_SHAPE（簽章再正確也一樣）；ATTESTATION.md:111"""
    env = dict(_env(payload), **{extra: 1})
    v = dsse.verify_envelope(env, PUB)
    assert (v.ok, v.reason) == (False, dsse.ENVELOPE_SHAPE)


def test_nd_008_keyid_is_sha256_of_raw_public_key():
    """ND-008: keyid = 32 位元組原始公鑰的 SHA-256 hex（64 位小寫 hex）；ATTESTATION.md:119-121"""
    for _ in range(20):
        k = Ed25519PrivateKey.generate().public_key()
        raw = k.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        assert len(raw) == 32 and keyid(k) == hashlib.sha256(raw).hexdigest()
        assert len(keyid(k)) == 64 and keyid(k) == keyid(k).lower()


@given(st.binary(max_size=40))
def test_nd_009_sign_bytes_rejects_non_bytes_key_types(payload):
    """ND-009: 簽署只收 bytes 與 Ed25519 私鑰，否則 DsseInputError，不產生信封；dsse.py:_sign_bytes"""
    import pytest

    with pytest.raises(dsse.DsseInputError):
        dsse._sign_bytes(payload.decode("latin-1"), KEY)  # type: ignore[arg-type]
    with pytest.raises(dsse.DsseInputError):
        dsse._sign_bytes(payload, "key")  # type: ignore[arg-type]
    assert json.dumps(_env(payload))  # a good call stays serialisable

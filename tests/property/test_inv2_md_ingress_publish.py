# ruff: noqa: E501, BLE001
# Sources: docs/PRESERVED_BEHAVIORS.md #1 (ingress) and #5 (verifier whitelist), docs/ISSUE_INTAKE.md (publish text),
# src/cairnwork_protocol/ingress.py, src/cairnwork/{issue_publish,provenance,verifier_spec}.py
import io
import re

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import issue_publish as ip
from cairnwork import provenance
from cairnwork.verifier_spec import VerifierRejected, parse_verifier
from cairnwork_protocol import ingress


class H(dict):
    """Header stand-in with get / get_all like http.client.HTTPMessage."""

    def __init__(self, items):
        super().__init__()
        self.items_ = items

    def get(self, k, d=None):
        v = [x for kk, x in self.items_ if kk.lower() == k.lower()]
        return v[0] if v else d

    def get_all(self, k, d=None):
        v = [x for kk, x in self.items_ if kk.lower() == k.lower()]
        return v or d


def _read(items, body=b""):
    try:
        return ("ok", ingress.read_body(H(items), io.BytesIO(body)))
    except ingress.IngressError as e:
        return ("err", e.code)


@given(st.text(max_size=20))
def test_nd_020_content_length_only_ascii_digits_le_8_and_exact_body(txt):
    """ND-020: Content-Length 只收 ≤8 位 ASCII 十進位；長度超過 1 MiB 回 BODY_TOO_LARGE；body 位元組不夠回 TRUNCATED；PRESERVED #1"""
    kind, val = _read([("Content-Length", txt)], b"x" * 16)
    s = txt.strip()
    valid = s.isascii() and s.isdecimal() and len(s) <= 8
    if not valid:
        assert (kind, val) == ("err", "INGRESS_LENGTH_INVALID")
    else:
        n = int(s)
        if n > ingress.MAX_BODY_BYTES:
            assert val == "INGRESS_BODY_TOO_LARGE"
        elif n <= 16:
            assert (kind, val) == ("ok", b"x" * n)
        else:
            assert val == "INGRESS_BODY_TRUNCATED"


def test_nd_021_framing_headers_fail_closed():
    """ND-021: 有 Transfer-Encoding（單獨或搭配 Content-Length）、缺 Content-Length、重複 Content-Length 一律拒收；PRESERVED #1"""
    assert _read([("Transfer-Encoding", "chunked")]) == (
        "err",
        "INGRESS_TRANSFER_ENCODING_UNSUPPORTED",
    )
    assert _read([("Transfer-Encoding", "identity"), ("Content-Length", "0")]) == (
        "err",
        "INGRESS_TRANSFER_ENCODING_UNSUPPORTED",
    )
    assert _read([]) == ("err", "INGRESS_LENGTH_REQUIRED")
    assert _read([("Content-Length", "1"), ("Content-Length", "1")], b"a") == (
        "err",
        "INGRESS_LENGTH_INVALID",
    )
    assert _read([("Content-Length", "1048577")]) == ("err", "INGRESS_BODY_TOO_LARGE")
    assert _read([("Content-Length", "1048576")], b"") == ("err", "INGRESS_BODY_TRUNCATED")
    assert _read([("Content-Length", "٣")], b"abc") == (
        "err",
        "INGRESS_LENGTH_INVALID",
    )  # Arabic-Indic digit


@given(st.text(max_size=30), st.text(min_size=1, max_size=30))
def test_nd_022_authorized_is_exact_case_sensitive_bearer(h, tok):
    """ND-022: authorized 只在 header 恰為 "Bearer "+token（區分大小寫）時為真；None、空 token 為假；PRESERVED #1"""
    assert ingress.authorized(h, tok) is (h == "Bearer " + tok)
    assert ingress.authorized("Bearer " + tok, tok) is True
    assert ingress.authorized("bearer " + tok, tok) is False
    assert ingress.authorized("Bearer " + tok + " ", tok) is False
    assert ingress.authorized(None, tok) is False
    assert ingress.authorized("Bearer ", "") is False


@pytest.mark.parametrize("v", [None, "", " ", "\t\n", 5, b"x"])
def test_nd_023_blank_or_nontext_token_is_refused(v):
    """ND-023: 沒有 token（None、空白、非字串）就不能啟動；PRESERVED #1"""
    with pytest.raises(ingress.IngressError) as ei:
        ingress.require_token(v)
    assert ei.value.code == "INGRESS_TOKEN_REQUIRED"


@pytest.mark.parametrize(
    "host",
    [
        "0.0.0.0",
        "::",
        "8.8.8.8",
        "192.168.1.5",
        "example.com",
        "",
        "127.0.0.1 ",
        "localhost.",
        "[::1]",
        "127.0.0.1\n",
        "0",
        "::ffff:8.8.8.8",
        "10.0.0.1",
    ],
)
def test_nd_024_non_loopback_bind_refused(host):
    """ND-024: 非 loopback 的綁定位址（含 0.0.0.0、::、主機名、尾端空白／換行）一律 INGRESS_BIND_NOT_LOOPBACK；PRESERVED #1"""
    with pytest.raises(ingress.IngressError) as ei:
        ingress.check_bind(host, 8080)
    assert ei.value.code == "INGRESS_BIND_NOT_LOOPBACK"


@pytest.mark.parametrize("host", ["127.0.0.1", "127.1.2.3", "::1", "localhost"])
def test_nd_025_loopback_bind_and_port_range(host):
    """ND-025: loopback 位址可綁；port 必須是 0..65535 的 int（bool、-1、65536、字串都拒）；PRESERVED #1"""
    ingress.check_bind(host, 0)
    ingress.check_bind(host, 65535)
    for bad in (-1, 65536, True, "80", 1.5, None):
        with pytest.raises(ingress.IngressError) as ei:
            ingress.check_bind(host, bad)  # pyright: ignore[reportArgumentType]
        assert ei.value.code == "INGRESS_BIND_PORT_INVALID"


@given(st.text(max_size=40))
def test_nd_026_provenance_clean_is_fullmatch_or_unknown(s):
    """ND-026: provenance.clean 只留下符合 VALUE 全字串的值，其餘（含尾端換行）一律 "unknown"；非字串一律 "unknown"；ISSUE_INTAKE 來源欄位"""
    out = provenance.clean(s)
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/+-]{0,79}", s):
        assert out == s
    else:
        assert out == "unknown"
    assert provenance.clean(s + "\n") in ("unknown",)
    for x in (None, 1, b"a", ["a"]):
        assert provenance.clean(x) == "unknown"


_val = st.one_of(
    st.text(max_size=12), st.sampled_from(["w1", "gpt-5:x", "a\nb", "", "x" * 81, "x" * 80])
)


@given(_val, _val, _val, st.text(max_size=20))
def test_nd_027_provenance_parse_roundtrip_only_exact_shape(w, r, o, subject):
    """ND-027: trailers 產生的訊息可被 parse 還原（值經 clean）；任何偏離（CR、多空行、多行主旨、錯序）全部變 unknown；provenance.py:36-52"""
    info = provenance.make(w, r, o)
    msg = (
        provenance.SUBJECT
        + subject.replace("\n", " ").replace("\r", " ")
        + provenance.trailers(info)
        + "\n"
    )
    assert provenance.parse(msg) == info
    assert provenance.parse(msg.replace("\n", "\r\n")) == provenance.UNKNOWN3
    assert provenance.parse(msg + "Extra: x\n") == provenance.UNKNOWN3
    assert provenance.parse("x\n" + msg) == provenance.UNKNOWN3
    assert provenance.parse(msg.replace("Worker", "Requested-Model", 1)) == provenance.UNKNOWN3
    lines = provenance.provenance_lines if False else None  # noqa: F841
    pl = ip.provenance_lines(info).split("\n")
    assert len(pl) == 3 and all(
        re.fullmatch(
            r"(Worker|Requested model|Observed model): [A-Za-z0-9][A-Za-z0-9._:/+-]{0,79}|(Worker|Requested model|Observed model): unknown",
            x,
        )
        for x in pl
    )


@given(
    st.dictionaries(
        st.sampled_from(["worker", "requested_model", "observed_model"]),
        st.one_of(st.none(), st.integers(), st.text(max_size=100)),
    )
)
def test_nd_028_provenance_lines_always_three_clean_lines(d):
    """ND-028: 貼進 PR 的來源三行無論輸入為何都是 3 行、值皆通過 clean（不夾換行、@、#、空白）；ISSUE_INTAKE 發佈"""
    out = ip.provenance_lines(d).split("\n")
    assert len(out) == 3
    for line in out:
        v = line.split(": ", 1)[1]
        assert v == provenance.clean(v)


@given(st.text(max_size=40))
def test_nd_029_failure_text_allowlisted_words_only(word):
    """ND-029: failure_text 的狀態字與階段字只取自允許清單；未知狀態寫 UNKNOWN，不回貼輸入文字；issue_publish.py:42"""
    t = ip.failure_text({"status": word, "phase": word, "uncomparable": word})
    if word not in ip.STATUSES:
        assert "`UNKNOWN`" in t
    if word not in ip.PHASES and word not in ip.STATUSES and word:
        assert (
            word not in t
            or word in "Cairnwork 沒有完成最後階段細節在本機輸出不貼這裡UNKNOWN`（）。"
        )
    assert "\n" not in t


@given(st.text(max_size=30))
def test_nd_030_refusal_code_is_fullmatch_or_REFUSED(c):
    """ND-030: refusal_code 只回 [A-Z0-9_]{1,64} 全字串，否則 "REFUSED"（尾端換行也算否）；issue_publish.py:57"""

    class E(Exception):
        code = c

    out = ip.refusal_code(E())
    assert out == (c if re.fullmatch(r"[A-Z0-9_]{1,64}", c) else "REFUSED")
    assert ip.refusal_code(ValueError("secret path /etc")) == "REFUSED"


@given(st.text(max_size=60))
def test_nd_031_pr_url_only_exact_repo_pull_url(u):
    """ND-031: pr_url 只在網址恰為該 repo 的 https://github.com/<repo>/pull/<數字> 時回傳，否則空字串（尾端換行、其他 repo、query 皆否）；issue_publish.py:26"""
    repo = "acme/widgets"
    ok = f"https://github.com/{repo}/pull/12"
    assert ip.pr_url(ok, repo) == ok
    for bad in (
        ok + "\n",
        ok + "/",
        ok + "?x=1",
        ok + " ",
        "http://github.com/acme/widgets/pull/12",
        "https://github.com/acme/other/pull/12",
        "https://github.com/acme/widgets/pull/",
        "https://github.com/acme/widgets/pull/１２",
    ):
        assert ip.pr_url(bad, repo) == ""
    out = ip.pr_url(u, repo)
    assert out in ("", u)


_ARGV_TOKENS = [
    "python3",
    "-m",
    "pytest",
    "-q",
    "-p",
    "no:cacheprovider",
    "tests/a.py",
    "tests/a.py::t",
    "tests/x y.py",
    "--rootdir=/",
    "-c",
    "/etc/x",
    "tests/../a.py",
    "tests/a.py\n",
    ";",
    "&&",
    "$(x)",
    "-x",
    "tests/",
    "/tests/a.py",
    "python",
    "tests/a.py::t[p]",
]


@given(st.lists(st.sampled_from(_ARGV_TOKENS), max_size=8))
def test_nd_032_verifier_whitelist_exact_form(tail):
    """ND-032: 驗證指令只接受 python3 -m pytest 加（-q、-p no:cacheprovider）與 tests/*.py 目標；其他任何 token、換行、.. 一律 VerifierRejected；PRESERVED #5"""
    _check_whitelist(tail)


@pytest.mark.parametrize("token", _ARGV_TOKENS)
def test_nd_032_each_token_beside_a_valid_target(token):
    """Every listed token on its own: 25 random lists leave some of them out."""
    _check_whitelist([token, "tests/a.py"])
    _check_whitelist(["tests/a.py", token])


def _check_whitelist(tail):
    argv = ["python3", "-m", "pytest", *tail]
    try:
        spec = parse_verifier("v", argv)
    except VerifierRejected:
        accepted = False
    else:
        accepted = True
        assert spec.targets and all(
            t.startswith("tests/") and t.split("::")[0].endswith(".py") for t in spec.targets
        )
        assert all("\n" not in t and ".." not in t.split("/") for t in spec.targets)
    rest, i, targets = tail, 0, 0
    legit = True
    while i < len(rest):
        if rest[i] == "-q":
            i += 1
        elif rest[i : i + 2] == ["-p", "no:cacheprovider"]:
            i += 2
        elif rest[i] in ("tests/a.py", "tests/a.py::t", "tests/a.py::t[p]"):
            targets += 1
            i += 1
        else:
            legit = False
            break
    assert accepted == (legit and targets > 0)


@pytest.mark.parametrize(
    "argv",
    [
        ["sh", "-c", "x"],
        ["python3", "-c", "x"],
        ["python3", "-m", "pip"],
        ["python3", "-m", "pytest"],
        "python3 -m pytest tests/a.py",
        None,
        [1],
        ["python3", "-m", "pytest", "tests/a.py", None],
    ],
)
def test_nd_033_verifier_malformed_argv_rejected(argv):
    """ND-033: argv 不是字串清單、前綴不是 python3 -m pytest、沒有目標時一律 VerifierRejected（不拋別種例外）；PRESERVED #5"""
    with pytest.raises(VerifierRejected):
        parse_verifier("v", argv)

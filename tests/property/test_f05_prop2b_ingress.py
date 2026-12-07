"""F05 round 3: 2e7a189b87 (#135), the vetted network entry ``cairnwork_protocol.ingress``.

The commit ADDS the module; its parent has no ingress and no other listening entry, so there is
no parent behaviour to be red on. These properties pin the module on main (loopback-only bind,
exact bearer, Content-Length framing and the 1 MiB cap, fixed error codes). Under
PROP_PARENT_MODE=1 the module is absent and the tests skip: status UNPORTABLE, kept. A shim
standing in for the module would only make the test red against the shim's own code, so none
is installed (see the PR text).
"""

from __future__ import annotations

import http.client
import importlib
import io
import os
import threading
from email.message import Message
from typing import Any

import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

_FAST = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)
_SERVE = settings(max_examples=3, deadline=None)  # each example binds a loopback socket


def _ingress() -> Any:
    try:
        return importlib.import_module("cairnwork_protocol.ingress")
    except ModuleNotFoundError as exc:
        if exc.name != "cairnwork_protocol.ingress":
            raise
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip("cairnwork_protocol.ingress not present in this revision")
    raise AssertionError("cairnwork_protocol.ingress is missing on main")


def _headers(**fields: str) -> Message:
    message = Message()
    for key, value in fields.items():
        message[key.replace("_", "-")] = value
    return message


@given(host=st.ip_addresses(v=4).map(str).filter(lambda text: not text.startswith("127.")))
@example(host="0.0.0.0")  # noqa: S104 - the refused address, not a bind
@example(host="10.0.0.1")
@_FAST
def test_a_non_loopback_bind_is_refused(host: str) -> None:
    mod = _ingress()
    with pytest.raises(mod.IngressError) as caught:
        mod.check_bind(host, 0)
    assert caught.value.code == "INGRESS_BIND_NOT_LOOPBACK"
    mod.check_bind("localhost", 0)
    mod.check_bind("127.0.0.1", 0)


@given(token=st.text("abcXYZ019-_", min_size=1, max_size=12))
@_FAST
def test_only_the_exact_bearer_header_is_authorized(token: str) -> None:
    mod = _ingress()
    assert mod.authorized(f"Bearer {token}", token) is True
    for wrong in (
        f"bearer {token}",
        f"Bearer  {token}",
        f"Bearer {token} ",
        f"Bearer {token}x",
        token,
        "",
    ):
        assert mod.authorized(wrong, token) is False, wrong
    assert mod.authorized(None, token) is False
    assert mod.authorized(f"Bearer {token}", "") is False


@given(size=st.integers(0, 40), limit=st.integers(0, 40))
@_FAST
def test_the_body_cap_is_exact_and_framed_by_content_length(size: int, limit: int) -> None:
    mod = _ingress()
    body = b"x" * size
    if size > limit:
        with pytest.raises(mod.IngressError) as caught:
            mod.read_body(_headers(Content_Length=str(size)), io.BytesIO(body), limit)
        assert (caught.value.code, caught.value.status) == (
            "INGRESS_BODY_TOO_LARGE",
            413,
        )
    else:
        got = mod.read_body(_headers(Content_Length=str(size)), io.BytesIO(body), limit)
        assert got == body
    assert mod.MAX_BODY_BYTES == 1 << 20


@given(length=st.sampled_from(["", "-1", "+3", "1.5", "0x10", "١٢", "9" * 9, "1 2"]))
@_FAST
def test_a_malformed_length_or_transfer_coding_is_refused(length: str) -> None:
    mod = _ingress()
    cases = (
        (_headers(Content_Length=length), {"INGRESS_LENGTH_INVALID", "INGRESS_BODY_TOO_LARGE"}, None),
        (
            _headers(Content_Length="2", Transfer_Encoding="chunked"),
            {"INGRESS_TRANSFER_ENCODING_UNSUPPORTED"},
            400,
        ),
        (_headers(), {"INGRESS_LENGTH_REQUIRED"}, 411),
    )
    for headers, codes, status in cases:
        with pytest.raises(mod.IngressError) as caught:
            mod.read_body(headers, io.BytesIO(b"ab"))
        assert caught.value.code in codes, caught.value.code
        if status is not None:
            assert caught.value.status == status


@given(
    token=st.text("abc", min_size=1, max_size=6),
    wrong=st.sampled_from(["", "Bearer no", "x"]),
)
@_SERVE
def test_a_served_route_needs_the_token_and_answers_fixed_codes(token: str, wrong: str) -> None:
    mod = _ingress()
    server = mod.serve("127.0.0.1", 0, token, {"/echo": lambda body: (200, {"n": len(body)})})
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        port = server.server_port

        def post(path: str, auth: str, body: bytes) -> tuple[int, bytes]:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            conn.request("POST", path, body, {"Authorization": auth})
            reply = conn.getresponse()
            data = reply.read()
            conn.close()
            return reply.status, data

        assert post("/echo", f"Bearer {token}", b"abc") == (200, b'{"n": 3}')
        assert post("/echo", wrong, b"abc") == (
            401,
            b'{"error": "INGRESS_UNAUTHORIZED"}',
        )
        assert post("/nope", f"Bearer {token}", b"")[0] == 404
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
        conn.putrequest("POST", "/echo")  # declares a body one byte over the cap, sends none
        conn.putheader("Authorization", f"Bearer {token}")
        conn.putheader("Content-Length", str((1 << 20) + 1))
        conn.endheaders()
        reply = conn.getresponse()
        assert (reply.status, reply.read()) == (
            413,
            b'{"error": "INGRESS_BODY_TOO_LARGE"}',
        )
        conn.close()
    finally:
        server.shutdown()
        server.server_close()


def test_serve_refuses_a_non_loopback_host_and_an_empty_token() -> None:
    mod = _ingress()
    with pytest.raises(mod.IngressError) as bind:
        mod.serve("0.0.0.0", 0, "t", {})  # noqa: S104 - the refused address, not a bind
    assert bind.value.code == "INGRESS_BIND_NOT_LOOPBACK"
    with pytest.raises(mod.IngressError) as token:
        mod.serve("127.0.0.1", 0, "  ", {})
    assert token.value.code == "INGRESS_TOKEN_REQUIRED"

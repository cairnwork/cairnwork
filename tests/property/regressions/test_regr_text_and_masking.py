"""Regression tests for fixed bugs in secret masking and text cleaning (task A, 2026-12-14).

Each test names the bug commit it pins; it fails on that commit's parent and passes on main.
Self-contained: imports ``src`` only, no network, no tests/ helpers.
"""

from __future__ import annotations

import time

from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.p2p_probe_log import mask_secrets
from cairnwork.survivor_argv import Survivors, listing

ITEM_CHARS, MAX_LISTED = 200, 5  # literals: the constants did not exist before the fix
_PROP = settings(max_examples=60, deadline=None)
_KEYS = ["token", "password", "secret", "api_key", "private_key", "access_token", "passwd"]
_PREFIX = st.text(alphabet="ABCDEFGHIJKLMNOPRSTUVWXYZ", min_size=1, max_size=8)
_VALUE = st.text(alphabet="qxzjkvw", min_size=8, max_size=20)


# bug commit 4383682b (#1161): a name written with full-width letters and a full-width underscore
# (or cut by one after a dash) was not matched as a secret name
_FULL = {c: chr(ord(c) + 0xFEE0) for c in "ABCDEFGHIJKLMNOPQRSTUVWXYZ"}


@_PROP
@given(
    pair=st.sampled_from(
        [("GITHUB", "TOKEN"), ("API", "KEY"), ("DB", "PASSWORD"), ("APP", "SECRET")]
    ),
    value=_VALUE,
)
def test_fullwidth_underscore_name_is_masked(pair: tuple[str, str], value: str) -> None:
    left, key = pair
    name = "".join(_FULL[c] for c in left) + "\uff3f" + "".join(_FULL[c] for c in key)
    out = mask_secrets(f"{name}={value}")
    assert value not in out


# bug commit 3b359f52 (#1145): URL-credential removal rescanned the whole text for every "://",
# so 12k+ schemes in a 64 KiB log took seconds
def test_mask_secrets_url_userinfo_pass_is_linear() -> None:
    text = ("a://" * 12000) + ("x" * (64 * 1024 - 48000))
    start = time.perf_counter()
    mask_secrets(text)
    elapsed = time.perf_counter() - start
    assert elapsed < 1.5, f"64 KiB of schemes took {elapsed:.2f}s"


# bug commit 230dd651 (#1826): listing() trusted its argv items, so control characters, record
# delimiters and very long items reached the output
@_PROP
@given(
    items=st.lists(st.text(max_size=400), min_size=1, max_size=MAX_LISTED),
    marker=st.sampled_from(["::", "##[", "[", "]", ";", "\x1b[31m", "\x00", "‮"]),
)
def test_survivor_listing_cleans_every_item(items: list[str], marker: str) -> None:
    dirty = tuple(marker + item for item in items)
    out = listing(Survivors(len(dirty), argv=dirty))
    for bad in ("::", "##[", "\x1b", "\x00", "‮"):
        assert bad not in out
    for item in out.split("argv: ", 1)[-1].split(", "):
        assert len(item) <= ITEM_CHARS + 3 + 40  # item cut, "..." mark, trailing evidence text

"""Regression tests for fixed bugs in notary, attest and receipt-binding checks (task A).

Each test names the bug commit it pins; it fails on that commit's parent and passes on main.
Self-contained: imports ``src`` only, no network, no tests/ helpers.
"""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import notary, notary_verify, protection
from cairnwork_attest import binding_extras, checkrun

_PROP = settings(max_examples=60, deadline=None)


# bug commit 3a0e224d (#709): a request whose binding names no host grade read as the host's own
# grade, so the same record got a different level on macOS and on Linux
@_PROP
@given(
    n_blackbox=st.integers(min_value=1, max_value=4),
    n_plain=st.integers(min_value=0, max_value=3),
    host_macos=st.booleans(),
    binding=st.sampled_from([None, {}, {"protection": ""}, {"protection": 7}]),
)
def test_unknown_host_grade_is_the_macos_grade_on_any_reader(
    n_blackbox: int, n_plain: int, host_macos: bool, binding: Any
) -> None:
    ids = [f"{protection.PREFIX}v{i}" for i in range(n_blackbox)] + [
        f"p{i}" for i in range(n_plain)
    ]
    request = {"acceptance_contract": {"required_verifier_ids": ids}}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(protection, "on_macos", lambda: host_macos)
        assert notary._level(request, binding) == protection.level(ids, macos=True)


# bug commit 8029dc4e (#923): a stored request that parses as JSON but cannot be re-serialised
# (an int over the digit limit, nesting past the recursion limit) raised instead of reading as
# "not verified"
@_PROP
@given(digits=st.integers(min_value=5000, max_value=9000))
def test_unserialisable_request_reads_as_not_verified(digits: int) -> None:
    request = {"acceptance_contract": {"n": 10**digits}}
    assert notary_verify._is_verified(200, "VERIFIED", "VALID", {}, request, "sha256:00") is False


# bug commit f82c2a15 (#778): the check-run summary treated any status that merely starts with
# VERIFIED (VERIFIED_RECORD_*) as verified
_FACTS = {
    "candidate": "c" * 40, "base": "b" * 40, "statement_sha256": "d" * 64,
    "test_source": "ts", "keyid": "k1",
}  # fmt: skip


@_PROP
@given(suffix=st.text(alphabet="ABCDEFGHIJKLMNOPQRSTUVWXYZ_", min_size=1, max_size=20))
def test_longer_code_starting_with_verified_is_not_verified(suffix: str) -> None:
    summary = checkrun.build_summary(_FACTS, "VERIFIED_" + suffix, full=True)
    assert "were not verified by this step" in summary
    assert "Checked against" not in summary


@_PROP
@given(tail=st.sampled_from(["", ", signature only", " (full)"]))
def test_plain_verified_status_is_still_verified(tail: str) -> None:
    summary = checkrun.build_summary(_FACTS, "VERIFIED" + tail, full=True)
    assert "were not verified by this step" not in summary


# bug commit f1e021de (#870 item 5): the receipt binding accepted any number of deleted test
# paths while its sibling list capped at 8
@_PROP
@given(count=st.integers(min_value=9, max_value=40))
def test_deleted_test_paths_over_eight_are_refused(count: int) -> None:
    paths = sorted(f"tests/test_{i:03d}.py" for i in range(count))
    assert binding_extras._deleted_paths(paths) is False


@_PROP
@given(count=st.integers(min_value=0, max_value=8))
def test_deleted_test_paths_up_to_eight_are_accepted(count: int) -> None:
    paths = sorted(f"tests/test_{i:03d}.py" for i in range(count))
    assert binding_extras._deleted_paths(paths) is True

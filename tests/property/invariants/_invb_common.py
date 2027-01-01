"""Shared settings for tests/property/invariants (task B: implicit invariants).

Budget (integration owner 12/14): max_examples <= 100, deadline=None, no network. The default
profile is small enough for the PR job; ``INVB_PROFILE=nightly`` only raises the example count.
A passing property is "held on the generated examples", not a formal proof.
"""

from __future__ import annotations

import os

from hypothesis import HealthCheck, settings

_COMMON = {
    "deadline": None,
    "derandomize": True,
    "suppress_health_check": [HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
}
settings.register_profile("invb_default", max_examples=60, **_COMMON)
settings.register_profile("invb_slow", max_examples=15, **_COMMON)  # git / sqlite per example
settings.register_profile("invb_nightly", max_examples=1000, **_COMMON)


def pick(name: str = "invb_default") -> settings:
    """Settings for one test; the nightly profile replaces both sizes."""
    if os.environ.get("INVB_PROFILE") == "nightly":
        return settings.get_profile("invb_nightly")
    return settings.get_profile(name)

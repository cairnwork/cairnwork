"""Regression tests for fixed bugs in sweep-scope checking and the PAUSE secret scan (task A).

Each test names the bug commit it pins; it fails on that commit's parent and passes on main.
Self-contained: imports ``src`` / ``experimental`` only, no network, no tests/ helpers.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

from hypothesis import given, settings
from hypothesis import strategies as st

_PROP = settings(max_examples=40, deadline=None)
_NAME = st.from_regex(r"[a-z][a-z0-9]{1,8}", fullmatch=True)


# bug commit 3e3097bd (#1876): a run dir spelled through a symlink whose target lies inside the
# declared run root was refused because its spelling was outside the root; with ``resolve`` the
# realpath is what is judged and returned
@_PROP
@given(run=_NAME, attempt=_NAME)
def test_run_dir_spelled_through_a_link_is_judged_by_its_realpath(run: str, attempt: str) -> None:
    from cairnwork.proc_cwd import scope

    with tempfile.TemporaryDirectory() as raw:
        top = Path(os.path.realpath(raw))
        root = top / "real" / run
        (root / attempt).mkdir(parents=True)
        (top / "link").symlink_to(top / "real")
        spelled = top / "link" / run / attempt
        assert scope([spelled], [root], resolve=True) == (str(root / attempt),)


@_PROP
@given(run=_NAME, attempt=_NAME)
def test_a_link_out_of_the_run_root_is_still_refused(run: str, attempt: str) -> None:
    from cairnwork.proc_cwd import OutOfScope, scope

    with tempfile.TemporaryDirectory() as raw:
        top = Path(os.path.realpath(raw))
        root = top / "real" / run
        (top / "elsewhere" / attempt).mkdir(parents=True)
        root.mkdir(parents=True)
        (root / attempt).symlink_to(top / "elsewhere" / attempt)
        try:
            scope([root / attempt], [root], resolve=True)
        except OutOfScope:
            return
        raise AssertionError("a link pointing out of the run root was accepted")


# bug commit c2854039 (#1886): the PAUSE secret scan did not name Token / ApiKey / Digest
# Authorization schemes
_VALUE = st.text(alphabet="abcdefghjkmnpqrstuvwxyz0123456789", min_size=8, max_size=24)


@_PROP
@given(
    scheme=st.sampled_from(["Token", "ApiKey", "Api-Key", "token", "apikey"]),
    value=_VALUE,
    sep=st.sampled_from([": ", "=", ":"]),
)
def test_authorization_token_and_apikey_schemes_are_a_secret(
    scheme: str, value: str, sep: str
) -> None:
    from experimental.pause.secrets_scan import scan

    assert scan(f"Authorization{sep}{scheme} {value}"), scheme


@_PROP
@given(value=_VALUE)
def test_authorization_digest_scheme_is_a_secret(value: str) -> None:
    from experimental.pause.secrets_scan import scan

    assert scan(f"Authorization: Digest {value}")

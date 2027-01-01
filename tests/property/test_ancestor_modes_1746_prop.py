"""#1746 (Refs #1045) as a property. The account may traverse to a directory when every part of
the path may be entered. A part that the operator *cannot read* below an enterable parent is
unknown, so it counts as reachable (the run then masks it: errs toward masking). A part that
*does not exist*, is no directory, fails to stat otherwise, or has no parent before it, is not."""

from __future__ import annotations

import errno
import os
import stat
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork_sandbox import bwrap_reach

NAMES = st.lists(st.sampled_from(["a", "b", "home", "u"]), min_size=1, max_size=5)
ERRORS = {
    "cannot read": errno.EACCES,
    "not permitted": errno.EPERM,
    "does not exist": errno.ENOENT,
    "not a directory": errno.ENOTDIR,
    "io error": errno.EIO,
}
UNREADABLE = ("cannot read", "not permitted")


def _ask(parts: list[str], at: int, kind: str, closed: int | None) -> bool:
    """Ask about ``/parts...`` on a fake tree: part ``at`` (0 is ``/``) fails with ``kind``,
    part ``closed`` is a root-owned 0700 directory, all others are 0755."""
    chain = ["/"]
    for name in parts:
        chain.append(os.path.join(chain[-1], name))

    def lstat(path, *args, **kwargs):
        index = chain.index(path)
        if index == at:
            raise OSError(ERRORS[kind], kind, path)  # OSError picks the subclass from errno
        mode = stat.S_IFDIR | (0o700 if index == closed else 0o755)
        return os.stat_result((mode, 1, 1, 1, 0, 0, 0, 0, 0, 0))

    with (
        mock.patch.object(bwrap_reach.os, "lstat", lstat),
        mock.patch.object(bwrap_reach, "_has_acl", lambda _path: False),
    ):
        return bwrap_reach.account_may_traverse(chain[-1])


@given(NAMES, st.integers(0, 5), st.sampled_from(sorted(ERRORS)))
@example(["home", "u"], 2, "cannot read")  # the bug: the parent's mode refused the stat (Linux)
@example(["home", "u"], 2, "does not exist")
@example(["home"], 0, "cannot read")  # no enterable parent before the first part
def test_only_an_unreadable_part_below_an_enterable_parent_counts_as_reachable(parts, at, kind):
    at %= len(parts) + 1
    got = _ask(parts, at, kind, None)
    assert got is (kind in UNREADABLE and at > 0), f"{parts!r} part {at} {kind}: {got!r}"


@given(NAMES, st.integers(0, 5), st.integers(0, 5), st.sampled_from(sorted(ERRORS)))
@example(["home", "u", "a"], 1, 2, "cannot read")
def test_a_closed_part_above_the_failure_is_never_reachable(parts, closed, at, kind):
    closed %= len(parts)
    at = closed + 1 + at % (len(parts) - closed)
    got = _ask(parts, at, kind, closed)
    assert got is False, f"{parts!r} closed {closed}, part {at} {kind}: {got!r}"

"""#1717 (Refs #1348) as a property. A directory counts as closed to the verifier account only
when that is shown: no ``o+x``; ``u+x`` only for root or the operator; ``g+x`` only for a group
that a complete user table shows to hold nobody but the owner. Anything unprovable counts as
reachable, so the run masks it."""

from __future__ import annotations

import os
import stat
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork_sandbox import bwrap_reach

OPERATOR, OWNER, OTHER, GID = 1000, 1001, 1002, 50
NAME = {0: "root", OPERATOR: "operator", OWNER: "owner", OTHER: "other"}
# which of the three user database reads fails, and how
FAILURES = st.sampled_from(
    [None, ("getgrgid", KeyError), ("getpwuid", KeyError), ("getpwall", OSError)]
)
GIDS = st.sampled_from([GID, GID + 1])


def _ask(mode: int, uid: int, members: list[str], table: dict[int, int], failure) -> bool:
    """Ask about ``/d``: ``/`` is open, ``d`` has ``mode``, owner ``uid`` and group GID. ``table``
    is the listed users (uid -> primary gid)."""

    def reads(name, value):
        def read(*_args):
            if failure is not None and failure[0] == name:
                raise failure[1](name)
            return value

        return read

    def lstat(path, *args, **kwargs):
        bits, who = (0o755, 0) if path == "/" else (mode, uid)
        return os.stat_result((stat.S_IFDIR | bits, 1, 1, 1, who, GID, 0, 0, 0, 0))

    users = [SimpleNamespace(pw_uid=u, pw_gid=g, pw_name=NAME[u]) for u, g in table.items()]
    with (
        mock.patch.object(os, "lstat", lstat),
        mock.patch.object(os, "geteuid", lambda: OPERATOR),
        mock.patch.object(bwrap_reach, "_has_acl", lambda _path: False),
        mock.patch.object(
            bwrap_reach.grp, "getgrgid", reads("getgrgid", SimpleNamespace(gr_mem=members))
        ),
        mock.patch.object(
            bwrap_reach.pwd, "getpwuid", reads("getpwuid", SimpleNamespace(pw_name=NAME[uid]))
        ),
        mock.patch.object(bwrap_reach.pwd, "getpwall", reads("getpwall", users)),
    ):
        return bwrap_reach.account_may_traverse("/d")


@given(st.sampled_from([0, OPERATOR, OWNER]), st.sampled_from([0o700, 0o600]))
@example(OWNER, 0o700)  # the bug: a third user's 0700 directory (it may be the account's)
@example(OPERATOR, 0o700)
@example(0, 0o700)
def test_owner_execute_opens_only_a_directory_of_neither_root_nor_the_operator(uid, mode):
    got = _ask(mode, uid, [], {uid: GID}, None)
    assert got is (uid == OWNER and mode == 0o700), f"uid {uid} mode {mode:o}: {got!r}"


@given(
    st.sampled_from([0, OPERATOR, OWNER]),
    st.lists(st.sampled_from(["owner", "other"]), max_size=2),
    st.dictionaries(st.sampled_from([0, OPERATOR, OWNER, OTHER]), GIDS, max_size=4),
    FAILURES,
)
@example(OPERATOR, [], {}, None)  # the bug: enumeration off, the table proves nothing
@example(OPERATOR, [], {OTHER: GID + 1}, None)  # a partial table without the owner
@example(OPERATOR, [], {OPERATOR: GID}, ("getpwall", OSError))  # the table cannot be listed
@example(OPERATOR, [], {OPERATOR: GID}, None)  # a user-private group stays closed
def test_group_execute_is_closed_only_when_the_group_is_proven_private(
    uid, members, table, failure
):
    try:
        got = _ask(0o010, uid, members, table, failure)
    except OSError as exc:
        got = f"raised {exc!r}"
    proven_private = (
        failure is None
        and uid in table
        and all(member == NAME[uid] for member in members)
        and not any(g == GID and u != uid for u, g in table.items())
    )
    assert got is (not proven_private), f"uid {uid} {members} {table} {failure}: {got!r}"

"""#1930 (Closes #1472): on the verifier-account path an existing daemon socket is masked even when
the account cannot reach it while the policy is built. The first directory the account may not
enter gets a 0555 tmpfs, once however many sockets sit below it. A reachable socket still gets
``/dev/null`` (the control). The one exception: a tmpfs that would hide a read or write root is
left out, and that socket gets no mask at all; a directory that only shares a name prefix with a
root does not count. Where no directory can be named (the path is not a directory),
``first_unreachable_dir`` answers ``""``, not None.

The tree, its modes and the sockets (plain files) are real; only the socket list is replaced."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork_sandbox import bwrap, bwrap_reach

_ROOTS = ("sibling", "read-at", "read-below", "write-at", "write-below")


def _masks(text: str) -> tuple[list[str], list[str]]:
    """The targets of every 0555 tmpfs and of every ``/dev/null`` bind in the policy."""
    argv = text.splitlines()
    tmpfs = [
        argv[i + 3]
        for i in range(len(argv) - 3)
        if argv[i : i + 3] == ["--perms", "0555", "--tmpfs"]
    ]
    null = [
        argv[i + 2] for i in range(len(argv) - 2) if argv[i : i + 2] == ["--ro-bind", "/dev/null"]
    ]
    return tmpfs, null


@given(
    depth=st.integers(1, 3),
    closed=st.sets(st.integers(0, 2)),
    socks=st.integers(1, 3),
    root=st.sampled_from(_ROOTS),
)
@example(depth=2, closed={0, 1}, socks=2, root="sibling")  # hidden by the outer closed dir, once
@example(depth=2, closed={1}, socks=1, root="write-below")  # the tmpfs would hide a root
@example(depth=1, closed=set(), socks=1, root="sibling")  # reachable: /dev/null
def test_an_existing_socket_is_masked_whether_or_not_it_is_reachable_now(
    depth: int, closed: set[int], socks: int, root: str
) -> None:
    top = Path(tempfile.mkdtemp(prefix="p1930-", dir="/tmp")).resolve()
    try:
        top.chmod(0o755)
        home = top / "home"
        home.mkdir()
        dirs = [top.joinpath(*(f"d{j}" for j in range(i + 1))) for i in range(depth)]
        dirs[-1].mkdir(parents=True)
        files = [dirs[-1] / f"s{i}.sock" for i in range(socks)]
        for file in files:
            file.touch()
        shut = next((d for i, d in enumerate(dirs) if i in closed), None)
        anchor = shut or dirs[0]
        kind, _, where = root.partition("-")
        place = {"": anchor.with_name(anchor.name + "x"), "at": anchor, "below": anchor / "in"}
        placed = place[where]
        placed.mkdir(exist_ok=True)
        reads = (placed,) if kind == "read" else ()
        writes = (placed,) if kind != "read" else ()
        for i, path in enumerate(dirs):
            path.chmod(0o700 if i in closed else 0o755)

        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(bwrap, "_DANGEROUS_SOCKETS", tuple(map(str, files)))
            policy = bwrap.build_policy(reads, writes, home=home, mask_home_credentials=False)

        tmpfs, null = _masks(policy.text)
        if shut is None:
            assert (tmpfs, null) == ([], [str(f) for f in files])
        elif kind == "sibling":
            assert (tmpfs, null) == ([str(shut)], [])
        else:
            assert (tmpfs, null) == ([], [])
        first = bwrap_reach.first_unreachable_dir(str(dirs[-1]))
        assert first == (None if shut is None else str(shut))
        assert bwrap_reach.first_unreachable_dir(str(files[0])) == (
            "" if shut is None else str(shut)
        )
    finally:
        shutil.rmtree(top, ignore_errors=True)

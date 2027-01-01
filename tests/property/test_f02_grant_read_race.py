"""F02 (234a3d3667, #1361): ``VerifierAccount.grant_read`` acts on what it checked, not on a name.

Widening a tree's modes follows names; a name swapped for a symlink between the check and the
chmod must not widen the link's target, and a closed (mode 0) directory is widened and entered
so the files inside it are opened too.
"""

import os
import stat
import sys
import tempfile
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=25, deadline=None)
_NAME = st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8)


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only PROP_PARENT_MODE=1 turns an absent target into a skip."""
    try:
        loaded = __import__(module, fromlist=["*"])
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


@PROP_SETTINGS
@given(_NAME, st.sampled_from([0o600, 0o700, 0o400, 0o000]), st.booleans())
def test_a_name_swapped_for_a_link_before_the_chmod_never_widens_the_target(
    victim, mode, directory
):
    """The swap lands right after the walk checked the name; the link's target keeps its mode."""
    account = _need("cairnwork.verifier_account", "VerifierAccount")
    real_stat = os.stat
    with tempfile.TemporaryDirectory(prefix="f02-race-") as temp:
        base = Path(temp)
        outside = base / "outside"
        outside.mkdir(mode=0o700)
        target = outside / "t"
        if directory:
            target.mkdir(mode=mode | 0o700)
        else:
            target.write_text("x", encoding="utf-8")
        target.chmod(mode | 0o700 if directory else mode)
        tree = base / "tree"
        tree.mkdir(mode=0o700)
        path = tree / victim
        path.mkdir(mode=0o700) if directory else path.write_text("x", encoding="utf-8")
        before = stat.S_IMODE(target.stat().st_mode)
        swapped = []

        def swap() -> None:
            path.rename(tree / (victim + ".real"))
            path.symlink_to(target)
            swapped.append(1)

        def stat_with_swap(name: Any, *args: Any, **kwargs: Any) -> Any:
            hit = not swapped and Path(str(name)).name == victim
            by_handle = kwargs.get("dir_fd") is not None
            if hit and not by_handle:
                swap()  # a path-based chmod reads the mode of what the name is now
            result = real_stat(name, *args, **kwargs)
            if hit and by_handle:
                swap()  # a handle-based walk has already looked; the swap is after the check
            return result

        os.stat = stat_with_swap  # type: ignore[assignment]
        try:
            try:
                account.grant_read(tree)
            except OSError:
                pass  # refusing the swapped entry is the right outcome
        finally:
            os.stat = real_stat  # type: ignore[assignment]
        assert swapped
        assert stat.S_IMODE(target.stat().st_mode) == before, (oct(before), directory)


@PROP_SETTINGS
@given(st.lists(_NAME, min_size=1, max_size=3, unique=True))
def test_files_inside_a_closed_directory_are_opened_too(names):
    """A mode-0 directory is widened for its owner and entered; its files get read bits."""
    if sys.platform == "win32":
        pytest.skip("POSIX modes")
    account = _need("cairnwork.verifier_account", "VerifierAccount")
    with tempfile.TemporaryDirectory(prefix="f02-closed-") as temp:
        tree = Path(temp) / "tree"
        closed = tree / "closed"
        closed.mkdir(parents=True)
        for name in names:
            (closed / name).write_text("x", encoding="utf-8")
            (closed / name).chmod(0o600)
        closed.chmod(0)
        try:
            account.grant_read(tree)
            closed.chmod(closed.stat().st_mode | 0o700)  # only to inspect it below
            modes = [stat.S_IMODE((closed / n).stat().st_mode) for n in names]
        finally:
            closed.chmod(0o700)
    assert all(m & 0o044 == 0o044 for m in modes), [oct(m) for m in modes]

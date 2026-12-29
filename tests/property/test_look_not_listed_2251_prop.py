"""#2251 as a property: the dead-run cleanup's look can show an attempt's processes gone only
if it looked in every directory it had to. A verifier account that cannot be loaded, a run root
that cannot be listed, or (macOS) directories with no birth time make it "not listed"; with none
of these it stays listed, and it names every run directory under both roots. A root that is not
there (or is a file) is an answer, not a failed look."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import cleanup_sweep, proc_cwd
from cairnwork.confined import Sweep
from cairnwork.verifier_account import VerifierAccountError

AID = "a0123456789abcdef"
ROOT = st.sampled_from(["listable", "absent", "file", "unlistable", "loop"])
ACCOUNT = st.sampled_from(["unset", "loads", "refused"])
ERRORS = st.sampled_from([VerifierAccountError, OSError, ValueError, RuntimeError])
DIRS = st.lists(
    st.sampled_from([AID, f"{AID}-v-v1", f"{AID}-v-v1.work", f"{AID}-b-v2.x"]), max_size=3
)


class _Account:
    user = ""

    def __init__(self, root: Path) -> None:
        self.run_root = root


class _Intake:
    def __init__(self, run_root: Path, account) -> None:
        self.run_root, self._account = run_root, account

    def verifier_account(self):
        if isinstance(self._account, type):
            raise self._account("cannot be loaded")
        return self._account


def _root(path: Path, state: str, names) -> set[str]:
    """Make the root in ``state``; the run directories a look must find in it."""
    if state == "file":
        path.write_text("x")
    elif state == "loop":
        path.symlink_to(path)
    elif state != "absent":
        path.mkdir()
        for name in names:
            (path / name).mkdir(exist_ok=True)
        if state == "unlistable":
            path.chmod(0)
        else:
            return {os.path.realpath(path / name) for name in names}
    return set()


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a 000 directory")
@given(ROOT, ROOT, DIRS, DIRS, ACCOUNT, ERRORS, st.booleans(), st.booleans())
@example("listable", "absent", [AID], [], "unset", OSError, True, False)
@example("listable", "listable", [AID], [f"{AID}-v-v1"], "loads", OSError, False, True)
@example("listable", "absent", [AID], [], "unset", OSError, False, False)
@example("absent", "file", [], [AID], "loads", OSError, True, False)
def test_a_look_that_missed_something_is_never_gone(
    own, theirs, own_dirs, their_dirs, kind, error, macos, dated
):
    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        run_root, account_root = Path(tmp) / "runs", Path(tmp) / "acct"
        want = _root(run_root, own, own_dirs)
        found = _root(account_root, theirs, their_dirs)
        account = {"unset": None, "loads": _Account(account_root), "refused": error}[kind]
        if kind == "loads":
            want |= found
        patch.setattr(proc_cwd, "_MACOS", macos)
        patch.setattr(cleanup_sweep, "dirs_since", lambda dirs: 1.0 if dirs and dated else None)
        seen = {}

        def sweep(*head, **kw):
            seen.update(kw)
            return Sweep(listed=True)

        try:
            got = cleanup_sweep.look_for(sweep, _Intake(run_root, account), AID, "mark")()
        finally:
            for root in (run_root, account_root):
                if root.is_dir():
                    root.chmod(0o700)

        unread = {"unlistable", "loop"}
        missed = (
            kind == "refused"
            or own in unread
            or (kind == "loads" and theirs in unread)
            or bool(macos and want and not dated)
        )
        assert set(seen["cwd_dirs"]) == want
        assert seen["cwd_roots"] == [run_root, *([account_root] if kind == "loads" else [])]
        assert seen["cwd_since"] == (1.0 if want and dated else None)
        assert got.listed is not missed, "listed (so maybe gone) must mean nothing was missed"
        assert got.gone is not missed

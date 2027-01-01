"""#2249 as a property: the look for an attempt's run directories never turns a failed read into
"none there". Over the owner's run root and the verifier account's, one read (a root's listing or
a matching entry's check) may fail once: the dead run's look is "listed" only when everything was
read or the failure says the thing is not there, and it names exactly the directories it could
see. No process is read or signalled: the sweep is a stand-in."""

from __future__ import annotations

import errno
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import cleanup_sweep
from cairnwork.confined import Sweep

ATTEMPT = "a0123456789abcdef"
MATCHING = [ATTEMPT, f"{ATTEMPT}-q-v0", f"{ATTEMPT}-b2-v1.work", f"{ATTEMPT}-s-vbb.abc123"]
OTHER = [f"{ATTEMPT}x", f"{ATTEMPT}-q", "a999"]
ENTRIES = st.dictionaries(
    st.sampled_from(MATCHING + OTHER), st.sampled_from(["dir", "dir", "file", "link"]), max_size=4
)
ROOT: st.SearchStrategy[Any] = st.one_of(st.sampled_from(["missing", "file"]), ENTRIES, ENTRIES)
CODES = st.sampled_from([errno.EMFILE, errno.EIO, errno.EACCES, errno.ENOENT])


def _make(root: Path, shape: Any, outside: Path) -> None:
    if shape == "missing":
        return
    if shape == "file":
        root.write_text("")
        return
    root.mkdir()
    for name, kind in shape.items():
        if kind == "dir":
            (root / name).mkdir()
        elif kind == "file":
            (root / name).write_text("")
        else:
            (root / name).symlink_to(outside)


def _fail_once(patch: pytest.MonkeyPatch, call: str, path: str, code: int) -> list[str]:
    real, fired = getattr(os, call), []

    def once(target: Any = ".", *args: Any, **kwargs: Any) -> Any:
        if not fired and isinstance(target, str) and target == path:
            fired.append(target)
            raise OSError(code, os.strerror(code), target)
        return real(target, *args, **kwargs)

    patch.setattr(os, call, once)
    return fired


@given(st.data(), ROOT, st.none() | ROOT)
def test_a_failed_read_is_never_none_there(data, owner, verifier):
    with tempfile.TemporaryDirectory() as made:
        top = Path(made).resolve()
        outside = top / "outside"
        outside.mkdir()
        shapes = {top / "runs": owner}
        if verifier is not None:
            shapes[top / "acct"] = verifier
        for root, shape in shapes.items():
            _make(root, shape, outside)
        account = None
        if verifier is not None:
            account = SimpleNamespace(run_root=top / "acct", user="")
        intake = SimpleNamespace(run_root=top / "runs", verifier_account=lambda: account)

        reads: list[tuple[str, Path]] = []  # every read the look has to make
        for root, shape in shapes.items():
            if isinstance(shape, dict):
                reads.append(("scandir", root))
                reads += [("lstat", root / name) for name in shape if name in MATCHING]
        fault = data.draw(
            st.none() | st.tuples(st.sampled_from(reads), CODES) if reads else st.none()
        )

        seen = []
        for root, shape in shapes.items():
            if not isinstance(shape, dict) or (fault and fault[0] == ("scandir", root)):
                continue
            for name, kind in shape.items():
                if name in MATCHING and kind == "dir":
                    if not (fault and fault[0] == ("lstat", root / name)):
                        seen.append(str(root / name))

        asked: dict[str, Any] = {}

        def sweep(*_head: str, **kw: Any) -> Sweep:
            asked.update(kw)
            return Sweep(listed=True)

        with pytest.MonkeyPatch.context() as patch:
            # no birth times: they are another property, and not on every platform
            patch.setattr(cleanup_sweep, "dirs_since", lambda dirs: 0.0 if dirs else None)
            fired = []
            if fault:
                (call, path), code = fault
                fired = _fail_once(patch, call, str(path), code)
            look: Any = cleanup_sweep.look_for(sweep, intake, ATTEMPT, "")
            got = look()

        assert bool(fired) == bool(fault), "the drawn read was never made"
        unseen = fault is not None and fault[1] != errno.ENOENT
        assert got.listed == (not unseen), (
            f"a read that failed ({fault}) left the look listed={got.listed}"
        )
        assert sorted(asked["cwd_dirs"]) == sorted(seen)

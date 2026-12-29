"""#2258 as a property: whichever run directories of an attempt cannot be walked or removed
(too deep: RecursionError on a recursive Python; or an OSError), wherever in the walk it fails,
the clean-up raises nothing, names every directory that still holds a file, and finishes and
does not name every other one. The failures are injected, so no example depends on the Python
version or the depth of a tree. Each example uses its own temp dir."""

from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import verify_cleanup
from cairnwork.verifier_account import VerifierAccountError

AID = "a0123456789abcdef"
FILES = st.sets(st.sampled_from(["top.py", "d/mid.py", "d/e/low.py"]))
# per run directory: the files in it, and whether it can be walked and removed
DIRS = st.lists(st.tuples(FILES, st.booleans()), min_size=1, max_size=4)
WALKERS = st.sets(st.sampled_from(["walk", "fwalk"]), min_size=1)
ERRORS = st.sampled_from([RecursionError, PermissionError])
AFTER = st.integers(0, 2)  # entries a walk yields before it fails


def _build(root: Path, dirs) -> list[tuple[Path, bool]]:
    built = []
    for i, (files, bad) in enumerate(dirs):
        top = root / f"{AID}-v-v{i}.work"
        (top / "d" / "e").mkdir(parents=True)
        for name in files:
            (top / name).write_text("a hidden test")
        built.append((top, bad))
    return built


def _fail(patch, built, walkers, error, after) -> None:
    """The named walkers, and rmtree when ``walkers`` has it, fail for the bad directories."""
    bad = [(str(top), os.stat(top)) for top, is_bad in built if is_bad]

    def is_bad(top, dir_fd) -> bool:
        if dir_fd is not None and os.fspath(top) == ".":
            at = os.fstat(dir_fd)
            return any(os.path.samestat(at, seen) for _, seen in bad)
        return any(os.fspath(top).startswith(path) for path, _ in bad)

    def walker(real):
        def walk(top=".", *args, **kwargs):
            entries = real(top, *args, **kwargs)
            if not is_bad(top, kwargs.get("dir_fd")):
                return entries

            def failing():
                for _, entry in zip(range(after), entries, strict=False):
                    yield entry
                raise error("cannot see")

            return failing()

        return walk

    real_rmtree = shutil.rmtree

    def rmtree(path, *args, **kwargs):
        if is_bad(path, kwargs.get("dir_fd")):
            raise error("cannot see")
        return real_rmtree(path, *args, **kwargs)

    for name in walkers:
        if name == "rmtree":
            patch.setattr(shutil, "rmtree", rmtree)
        else:
            patch.setattr(os, name, walker(getattr(os, name)))


def _account(root: Path) -> Any:
    def remove(path):
        raise VerifierAccountError("the account cannot remove the owner's directory")

    return SimpleNamespace(run_root=root, user="", remove=remove)


def _holding(built) -> set[str]:
    """Looked at with the real walkers, after the failures are taken away."""
    return {top.name for top, _ in built if any(p.is_file() for p in top.rglob("*"))}


@given(DIRS, WALKERS, ERRORS, AFTER, st.sampled_from(["state root", "account root"]))
def test_emptying_names_what_it_could_not_and_finishes_the_rest(dirs, walkers, error, after, at):
    with tempfile.TemporaryDirectory() as tmp:
        built = _build(root := Path(tmp), dirs)
        with pytest.MonkeyPatch.context() as patch:
            _fail(patch, built, walkers, error, after)
            if at == "state root":
                named = set(verify_cleanup.strip_run_dirs(root, AID))
            else:
                named = set(verify_cleanup._remove_account_leftovers(_account(root), AID, False))
        bad = {top.name for top, is_bad in built if is_bad}
        assert _holding(built) <= named <= bad


@given(DIRS, WALKERS, ERRORS, AFTER)
def test_removing_names_what_stays_and_removes_the_rest(dirs, walkers, error, after):
    with tempfile.TemporaryDirectory() as tmp:
        built = _build(root := Path(tmp), dirs)
        intake = SimpleNamespace(verifier_account=lambda: _account(root))
        with pytest.MonkeyPatch.context() as patch:
            _fail(patch, built, walkers | {"rmtree"}, error, after)
            named = verify_cleanup.clear_account(intake, AID)  # the processes are gone
        bad = sorted(top.name for top, is_bad in built if is_bad)
        assert named == bad == sorted(os.listdir(root))

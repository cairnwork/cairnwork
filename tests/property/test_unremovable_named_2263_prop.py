"""#2263 as a property: for any mix of removable and unremovable directories, what stays is named
where the owner looks, what is gone is not, and one that stays does not stop the others.

``tests/test_deep_trees_named_2261.py`` states this for one directory per place. Here several are
drawn together. Two ways to stay: ``deep`` (``rmtree`` raises ``RecursionError``, patched, since
3.13 no longer recurses) and ``denied`` (a real 0500 directory, restored afterwards)."""

from __future__ import annotations

import contextlib
import io
import os
import shutil
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

import cairnwork.verifiers as verifiers
from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.run_scrub import close_private

REAL = shutil.rmtree


class Stuck:
    """Makes directories unremovable inside one example and undoes it afterwards."""

    def __init__(self):
        self.deep: set[Path] = set()
        self.locked: list[Path] = []

    def make(self, path: Path, how: str, depth: int = 0) -> None:
        path.mkdir(parents=True, exist_ok=True)
        if how == "deep":
            self.deep.add(path)
        elif how == "denied":
            inner = path.joinpath(*["d"] * depth, "locked")
            inner.mkdir(parents=True)
            (inner / "file").write_text("x")
            inner.chmod(0o500)
            self.locked.append(inner)

    def release(self) -> None:
        self.deep.clear()
        for inner in self.locked:
            with contextlib.suppress(OSError):
                inner.chmod(0o700)
        self.locked.clear()


@contextmanager
def world():
    with tempfile.TemporaryDirectory() as name:
        stuck = Stuck()

        def rmtree(path, *args, **kwargs):
            # what holds a deep tree cannot be removed either
            if any(d == Path(path) or Path(path) in d.parents for d in stuck.deep):
                raise RecursionError("maximum recursion depth exceeded")
            return REAL(path, *args, **kwargs)

        rmtree.avoids_symlink_attacks = REAL.avoids_symlink_attacks  # type: ignore[attr-defined]
        err = io.StringIO()
        try:
            with patch.object(shutil, "rmtree", rmtree), contextlib.redirect_stderr(err):
                yield Path(os.path.realpath(name)), stuck, err
        finally:
            stuck.release()


HOW = st.sampled_from(["gone", "deep", "denied"])
DEPTH = st.integers(0, 3)


@given(st.lists(st.tuples(HOW, DEPTH), min_size=1, max_size=5), st.booleans())
@example([("deep", 0), ("gone", 0)], False)
def test_every_checkout_that_stays_is_named(checkouts, under_account):
    account = types.SimpleNamespace(remove=lambda path: None) if under_account else None
    with world() as (root, stuck, err):
        works = []
        for i, (how, depth) in enumerate(checkouts):
            works.append(work := root / f"c{i}.work")
            stuck.make(work, how, depth)
        for i, work in enumerate(works):
            verifiers._remove_checkout(work, f"c{i}", account)
        stay = [w for w, (how, _) in zip(works, checkouts, strict=True) if how != "gone"]
        assert [w for w in works if w.exists()] == stay
        said = err.getvalue().splitlines()
        assert said == [f"ALERT verifier cleanup: {w} was not removed" for w in stay]


# where the unremovable thing is: run/ itself, the private directory, or a file beside run/
PRIVATE = st.sampled_from(["gone", "deep run", "denied run", "deep private", "denied beside"])


def _discard(root, stuck, privates, discard):
    """As a base run: the verifier closes each private directory, then its caller discards them."""
    runs, dirs = [], []
    for i, (where, depth) in enumerate(privates):
        private = root / f"c{i}.abcd1234"
        (private / "run").mkdir(parents=True)
        private.chmod(0o750)
        (log := private / "log.txt").write_text("a hidden test")
        if where != "gone":
            how, place = where.split()
            target = {"run": private / "run", "private": private, "beside": private / "guard"}
            stuck.make(target[place], how, depth)
        runs.append(types.SimpleNamespace(log_path=str(log)))
        dirs.append(private)
    for private in dirs:
        close_private(private, None, discard=discard)
    from cairnwork.run_tree import discard_runs  # here: the tree before the fix has none

    discard_runs(runs)
    return dirs


@given(st.lists(st.tuples(PRIVATE, DEPTH), min_size=1, max_size=4), st.booleans())
@example([("deep run", 0), ("gone", 0)], False)
def test_every_private_directory_that_stays_is_named(privates, discard):
    if not discard:  # nobody names these: see the xfail below
        privates = [(w if w.endswith(("run", "gone")) else "gone", d) for w, d in privates]
    with world() as (root, stuck, err):
        dirs = _discard(root, stuck, privates, discard)
        stay = {p for p, (where, _) in zip(dirs, privates, strict=True) if where != "gone"}
        assert {p for p in dirs if p.exists()} == stay
        said = err.getvalue()
        assert {p for p in dirs if str(p) in said} == stay, said
        for private, (where, _) in zip(dirs, privates, strict=True):
            if where.endswith(" run"):
                assert not (private / "log.txt").exists()  # the logs go although run/ stays


@pytest.mark.xfail(
    strict=True,
    reason="close_private(discard=False) does not try the private directory and discard_runs "
    "drops every error, so one that stays for a reason outside run/ is named nowhere. Shown by "
    "fault injection only: the sandbox cannot write there.",
)
@pytest.mark.parametrize("where", ["deep private", "denied beside"])
def test_a_private_directory_that_stays_outside_run_is_named(where):
    with world() as (root, stuck, err):
        (private,) = _discard(root, stuck, [(where, 0)], False)
        assert private.exists()
        assert str(private) in err.getvalue()


@given(st.lists(st.tuples(HOW, HOW, DEPTH), min_size=1, max_size=3))
@example([("gone", "deep", 0)])
def test_a_verify_run_is_named_until_its_clones_are_gone(attempts):
    with world() as (root, stuck, _):
        (state := root / "state").mkdir(mode=0o700)
        intake = Intake(state)
        marked, paths = [], {}
        for i, (scratch, clone, depth) in enumerate(attempts):
            attempt = f"a{i:016x}"
            paths[attempt] = (state / "verify-scratch" / attempt, intake.run_root / attempt)
            with module._marked(intake, attempt, None):  # None: a run with no verifier account
                for path, how in zip(paths[attempt], (scratch, clone), strict=True):
                    if how != "gone":
                        stuck.make(path, how, depth)
            if (scratch, clone) != ("gone", "gone"):
                marked.append(attempt)
        assert sorted(p.name for p in state.glob("verify-runs/*")) == marked
        out = module.cleanup(intake)
        # cleanup may get rid of a denied clone (it gives the permissions back): ask the disk
        left = [a for a in marked if any(p.exists() for p in paths[a])]
        deep = [f"a{i:016x}" for i, (s, c, _) in enumerate(attempts) if "deep" in (s, c)]
        assert set(deep) <= set(left)
        assert out.get("kept", []) == left, out
        assert out["cleaned"] == [a for a in marked if a not in left], out
        named = out.get("leftovers", {})
        assert sorted(named) == [a for a in left if paths[a][1].exists()], out
        assert all(a in names for a, names in named.items()), out
        stuck.release()
        assert module.cleanup(intake).get("kept", []) == []
        assert not list(state.glob("verify-runs/*"))

"""#2260: whichever of a dead or ending run's directories cannot be removed, and however the removal
fails (too deep to walk, or a file error that ``ignore_errors`` swallows), nothing raises, every
other directory still goes, and the marker stays exactly while something of that attempt stays, so
a later clean-up finishes the job."""

import os
import shutil
import tempfile
from pathlib import Path

import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from property import inv_profiles  # noqa: F401 - loads the profile
from test_cleanup_keeps_run_dirs import _quiet as _quiet  # noqa: F401 - fixture
from test_takeover_cwd import world  # noqa: F401 - fixture
from verify_helpers import FIX, base_of, candidate

from cairnwork import verify_candidate as module
from cairnwork.gitcmd import GitCommandError
from cairnwork.intake import Intake

ATTEMPTS = ("a0123456789abcdef", "afedcba9876543210")
PLACES = ("scratch", "clone", "checkout", "private")
MODES = st.sampled_from(["ok", "ok", "too-deep", "file-error"])
STUCK = st.fixed_dictionaries({(a, p): MODES for a in ATTEMPTS for p in PLACES})


def _break(patch, broken):
    """``rmtree`` and ``fwalk`` fail at and below each ``broken()`` top, as their real kinds do."""

    def mode_of(path):
        here = os.path.realpath(path) + "/"
        return next((m for top, m in broken().items() if here.startswith(top + "/")), None)

    def guard(real):
        def walk(path, *args, **kwargs):
            mode = None if kwargs.get("dir_fd") is not None else mode_of(path)
            if mode == "too-deep":
                raise RecursionError("maximum recursion depth exceeded")
            if mode == "file-error":
                if kwargs.get("ignore_errors"):
                    return None
                raise PermissionError(13, "Permission denied")
            return real(path, *args, **kwargs)

        return walk

    safe = shutil.rmtree.avoids_symlink_attacks
    for owner, name in ((shutil, "rmtree"), (os, "fwalk")):
        patch.setattr(owner, name, guard(getattr(owner, name)))
    shutil.rmtree.avoids_symlink_attacks = safe  # type: ignore[attr-defined]


def _orphans(state):
    """Two dead runs: a marker and one directory of each kind for both."""
    (state / "verify-runs").mkdir()
    intake = Intake(state)
    intake.run_root.mkdir(parents=True, exist_ok=True)
    places, tops = {}, {}
    for attempt in ATTEMPTS:
        (state / "verify-runs" / attempt).write_text("")
        name = f"{attempt}-x-v0000000000000001"
        for place, base, rel in (
            ("scratch", state / "verify-scratch", attempt),
            ("clone", intake.run_root, attempt),
            ("checkout", intake.run_root, f"{name}.work/{name}"),
            ("private", intake.run_root, f"{name}.abc12345/run/tmp"),
        ):
            places[attempt, place] = base / rel
            tops[attempt, place] = base / Path(rel).parts[0]
            (base / rel).mkdir(parents=True)
    return intake, places, tops


@given(stuck=STUCK)
@example(stuck={(a, p): "too-deep" for a in ATTEMPTS for p in PLACES})
def test_a_cleanup_removes_all_it_can_and_keeps_exactly_the_stuck_markers(tmp_path, world, stuck):  # noqa: F811
    intake, places, tops = _orphans(Path(tempfile.mkdtemp(dir=tmp_path)))
    broken = {os.path.realpath(tops[k]): m for k, m in stuck.items() if m != "ok"}
    held = {a for (a, _), m in stuck.items() if m != "ok"}
    with pytest.MonkeyPatch.context() as patch:
        _break(patch, lambda: broken)
        for _ in range(2):  # the second look meets the same directories
            out = module.cleanup(intake)
            assert set(out.get("kept", [])) == held, (stuck, out)
            assert {k for k, path in places.items() if path.exists()} == {
                k for k, m in stuck.items() if m != "ok"
            }
            assert {p.name for p in (intake.state / "verify-runs").iterdir()} == held
    assert set(module.cleanup(intake).get("cleaned", [])) == held
    assert not any(path.exists() for path in places.values())
    assert not list((intake.state / "verify-runs").iterdir())


@pytest.fixture
def refused(project):
    """A candidate outside the allowed files: the run makes its scratch clone and refuses."""
    base = base_of(project)
    return project, base, candidate(project, base, {"src/calc.py": FIX, "src/o.py": "x = 1\n"})


@given(mode=MODES, unprepared=st.booleans())
@example(mode="too-deep", unprepared=False)
@example(mode="file-error", unprepared=False)
def test_a_run_drops_its_marker_only_with_its_scratch_clone(tmp_path, refused, mode, unprepared):
    project, base, cand = refused
    state = Path(tempfile.mkdtemp(dir=tmp_path))
    state.chmod(0o700)
    (state / "config.json").write_text('{"verifier_account": false}')
    (state / "ACCEPTING").touch()
    scratch, markers = state / "verify-scratch", state / "verify-runs"
    scratch.mkdir(mode=0o700)
    real_git = module.run_git

    def run_git(cwd, *args, **kwargs):
        if unprepared and args[0] == "fetch" and cwd.parent.name == "verify-scratch":
            raise GitCommandError("fetch failed")
        return real_git(cwd, *args, **kwargs)

    def broken():
        return {} if mode == "ok" else {os.path.realpath(scratch): mode}

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(module, "run_git", run_git)
        _break(patch, broken)
        out = module.verify_candidate(
            Intake(state), repo=project, base=base, candidate=cand,
            allowed_files=("src/calc.py",),
            verifiers=(("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),),
        )  # fmt: skip
        assert out["status"] == "REFUSED", out  # a leftover never changes the run's own answer
        left = [p.name for p in scratch.iterdir()]
        assert len(left) == (mode != "ok")
        assert [p.name for p in markers.iterdir()] == left, (mode, unprepared)
        assert module.cleanup(Intake(state)).get("kept", []) == left
    module.cleanup(Intake(state))
    assert not list(scratch.iterdir()) and not list(markers.iterdir())

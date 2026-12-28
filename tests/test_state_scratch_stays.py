"""A run whose scratch clone cannot be removed at its end keeps its marker, so every later clean-up
names the attempt. Before, the clone (it held the deferred tests) stayed and nothing told."""

import shutil

import pytest
from verify_helpers import FIX, base_of, candidate

from cairnwork import verify_candidate as module
from cairnwork.gitcmd import GitCommandError
from cairnwork.intake import Intake

REAL = shutil.rmtree
CHECK = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),)


def _stuck(monkeypatch, how):
    """The removal of a scratch clone fails: a tree too deep, or a read-only directory in it."""

    def rmtree(path, *args, **kwargs):
        if getattr(path, "parent", path).name != "verify-scratch":
            return REAL(path, *args, **kwargs)
        if how == "too-deep":
            raise RecursionError("maximum recursion depth exceeded")
        if path.exists() and not (locked := path / "locked").exists():
            locked.mkdir()
            (locked / "f").write_text("x")
            locked.chmod(0o500)
        return REAL(path, *args, **kwargs)

    rmtree.avoids_symlink_attacks = REAL.avoids_symlink_attacks  # type: ignore[attr-defined]
    monkeypatch.setattr(shutil, "rmtree", rmtree)


def _run(state, project, files):
    base = base_of(project)
    return module.verify_candidate(
        Intake(state), repo=project, base=base, candidate=candidate(project, base, files),
        allowed_files=("src/calc.py",), verifiers=CHECK,
    )  # fmt: skip


def _names(state, where):
    return sorted(p.name for p in (state / where).iterdir())


RUNS = [
    pytest.param({"src/calc.py": FIX}, "VERIFIED", marks=pytest.mark.sandbox, id="verified"),
    pytest.param({"src/calc.py": FIX, "src/o.py": "x = 1\n"}, "REFUSED", id="refused"),
]


@pytest.mark.parametrize("how", ["too-deep", "read-only"])
@pytest.mark.parametrize(("files", "status"), RUNS)
def test_a_scratch_clone_that_stays_is_named_until_it_is_gone(
    project, state, monkeypatch, files, status, how
):
    with monkeypatch.context() as patch:
        _stuck(patch, how)
        out = _run(state, project, files)
        assert out["status"] == status, out  # the leftover does not change the run's own answer
        (name,) = _names(state, "verify-scratch")
        assert _names(state, "verify-runs") == [name]
        for _ in range(2):
            assert module.cleanup(Intake(state)) == {"cleaned": [], "kept": [name]}
    if how == "read-only":
        (state / "verify-scratch" / name / "locked").chmod(0o700)
    REAL(state / "verify-scratch" / name)
    assert module.cleanup(Intake(state)) == {"cleaned": [name]}
    assert _names(state, "verify-runs") == []


@pytest.mark.parametrize("how", ["too-deep", "read-only"])
def test_the_same_when_the_clone_could_not_be_prepared(project, state, monkeypatch, how):
    real = module.run_git

    def run_git(cwd, *args, **kwargs):
        if args[0] == "fetch" and cwd.parent.name == "verify-scratch":
            raise GitCommandError("fetch failed")
        return real(cwd, *args, **kwargs)

    monkeypatch.setattr(module, "run_git", run_git)
    _stuck(monkeypatch, how)
    out = _run(state, project, {"src/calc.py": FIX})
    assert out["status"] == "REFUSED" and "cannot prepare a scratch clone" in out["reason"]
    (name,) = _names(state, "verify-scratch")
    assert module.cleanup(Intake(state)) == {"cleaned": [], "kept": [name]}
    if how == "read-only":
        (state / "verify-scratch" / name / "locked").chmod(0o700)


@pytest.mark.parametrize(("files", "status"), RUNS)
def test_a_normal_run_leaves_no_marker_and_no_clone(project, state, files, status):
    assert _run(state, project, files)["status"] == status
    assert _names(state, "verify-scratch") == _names(state, "verify-runs") == []
    assert module.cleanup(Intake(state)) == {"cleaned": []}

"""#2264: a run whose ``.work`` checkout or private ``run/`` cannot be removed at its end keeps its
marker, so every later clean-up names the directory and tries again. Before, only that run's
ALERT named it: the marker went with the two clones."""

import os
import shutil
from pathlib import Path

import pytest
from conftest import commit_change
from test_deferred_tests import REGRESSION, make_test_commit
from verify_helpers import FIX, base_of, candidate, configure_origin

from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.verify_parts import drop_marker

REAL = shutil.rmtree
CHECK = (("pytest", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),)


def _stuck(path, which) -> bool:
    if not hasattr(path, "parts") or "runs" not in path.parts:
        return False
    return path.name.endswith(".work") if which == "work" else path.name == "run"


def _patch(monkeypatch, which, how, hit):
    """The removal of the run's checkout or private run/ fails: too deep, or a read-only dir."""

    def rmtree(path, *args, **kwargs):
        if not _stuck(path, which):
            return REAL(path, *args, **kwargs)
        hit.append(path)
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


def _markers(state):
    return sorted(p.name for p in (state / "verify-runs").iterdir())


def _unlock(state):
    for locked in (state / "runs").rglob("locked"):
        locked.chmod(0o700)


RUNS = [
    pytest.param({"src/calc.py": FIX}, "VERIFIED", marks=pytest.mark.sandbox, id="verified"),
    pytest.param({"src/calc.py": FIX, "src/o.py": "x = 1\n"}, "REFUSED", id="refused"),
]


@pytest.mark.sandbox  # a VERIFIED run makes both directories; a refused one makes neither
@pytest.mark.parametrize("how", ["too-deep", "read-only"])
@pytest.mark.parametrize("which", ["work", "run"])
def test_a_run_dir_that_stays_is_named_until_it_is_gone(project, state, monkeypatch, which, how):
    hit: list = []
    with monkeypatch.context() as patch:
        _patch(patch, which, how, hit)
        out = _run(state, project, {"src/calc.py": FIX})
        assert out["status"] == "VERIFIED", out  # the leftover does not change the run's answer
        assert hit and any(path.exists() for path in hit), hit  # the removal ran and failed
        (name,) = _markers(state)  # the directory stayed: the marker stays with it
        for _ in range(2):
            got = module.cleanup(Intake(state))
            assert got["cleaned"] == [] and got["kept"] == [name], got
            assert got["leftovers"][name], got  # named, by the later clean-ups too
    _unlock(state)
    assert module.cleanup(Intake(state)) == {"cleaned": [name]}
    assert _markers(state) == []


@pytest.mark.parametrize(("files", "status"), RUNS)
def test_a_run_that_leaves_nothing_has_no_marker(project, state, files, status):
    assert _run(state, project, files)["status"] == status
    assert _markers(state) == []
    assert module.cleanup(Intake(state)) == {"cleaned": []}


OTHER = "from calc import add\ndef test_other():\n    assert add(0, 0) == 1\n"  # passes on the base


def _p2p_logs(out) -> list[str]:
    """The verifier logs ``logs`` names when P2P ran: the verifier's and the P2P run's (every
    run directory carries the opaque tag, so the names do not tell them apart). Not any path
    that only says "p2p": the test's own temporary directory does."""
    assert out["p2p"]["applied"] == "whole-suite", out.get("p2p")
    logs = [p for p in out["logs"] if Path(p).is_absolute() and Path(p).name == "verifier.log"]
    assert len(logs) == 2, out["logs"]
    return logs


def _logs_left(out) -> list[str]:
    return [p for p in out["logs"] if Path(p).is_absolute() and not Path(p).exists()]


@pytest.mark.sandbox
@pytest.mark.parametrize(
    ("fix", "status"),
    [
        ("def add(a, b):\n    return a + b + (a == b == 0)\n", "VERIFIED"),
        (FIX, "FAILED"),  # breaks test_other: FAILED by P2P only
    ],
    ids=["verified", "failed-by-p2p"],
)
def test_a_run_with_p2p_keeps_its_logs_and_no_marker(project, state, fix, status):
    """The P2P run's private directory is kept on purpose (``logs`` names its verifier log): it
    is no leftover, the marker goes, and neither the next clean-up nor the next run removes it."""
    commit_change(project, {"tests/test_other.py": OTHER})
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    configure_origin(state, project)

    def run():
        return module.verify_candidate(
            Intake(state), repo=project, base=base, allowed_files=("src/calc.py",),
            candidate=candidate(project, base, {"src/calc.py": fix}), test_commit=test_commit,
            verifiers=(("v", ("python3", "-m", "pytest", "-q", "tests/test_regression.py")),),
        )  # fmt: skip

    out = run()
    assert out["status"] == status, out
    p2p = _p2p_logs(out)
    assert all(map(os.path.isfile, p2p)), out["logs"]  # P2P ran; its logs are kept
    assert _markers(state) == [] and _logs_left(out) == []
    assert module.cleanup(Intake(state)) == {"cleaned": []}
    assert all(map(os.path.isfile, p2p))
    nxt = _run(state, project, {"src/calc.py": fix})  # a next run (a test commit runs once)
    assert nxt["status"] and all(map(os.path.isfile, p2p))
    assert _markers(state) == [] and _logs_left(out) == []


class _Account:
    def __init__(self, root):
        self.run_root = root


ATTEMPT = "a" + "0" * 16
TAG = f"{ATTEMPT}-x-v0"  # every verifier run directory carries the opaque tag (run_tags)


def _drop(tmp_path, account, *, root=None) -> bool:
    marker = tmp_path / ATTEMPT
    marker.write_text("")
    runs = root or tmp_path / "runs"
    runs.mkdir(exist_ok=True)
    drop_marker(marker, runs, account, tmp_path / "no-clone")
    return marker.exists()


def _make(root, name, run=False, evidence=False):
    path = root / name
    path.mkdir(parents=True)
    (path / "verifier.log").write_text("log")
    if run:
        (path / "run").mkdir()
    if evidence:
        (path / ".evidence").write_text("")
    return path


STAYS = {
    "work-dir": lambda r: (r / f"{ATTEMPT}-x-v1.work").mkdir(),
    "work-dangling-link": lambda r: (r / f"{ATTEMPT}-x-v1.work").symlink_to(r / "gone"),
    "private-with-run": lambda r: _make(r, f"{TAG}.priv1", run=True),
    "evidence-private-with-run": lambda r: _make(r, f"{TAG}.priv1", run=True, evidence=True),
    "clone": lambda r: (r / f"{ATTEMPT}-x-v3").mkdir(),
    # a private directory that is itself a link counts as it is, not as its target's run/
    "private-link": lambda r: (r / f"{TAG}.priv1").symlink_to(_make(r, "elsewhere")),
    "index": lambda r: (r / f"{ATTEMPT}.index").write_text(""),
    # a private directory meant to go whole (base run): what stops its removal is its run/
    "discarded-private-with-run": lambda r: _make(r, f"{ATTEMPT}-x-v9.priv2", run=True),
}
GOES = {
    "nothing": lambda r: None,
    "p2p-private-kept": lambda r: _make(r, f"{TAG}.priv1"),
    "control-private-kept": lambda r: _make(r, f"{ATTEMPT}-x-v8.priv3"),
    "evidence-private-kept": lambda r: _make(r, f"{ATTEMPT}-v-v0.priv1", evidence=True),
    "other-attempt": lambda r: _make(r, "a" + "1" * 16 + "-x-v0.priv1", run=True),
}


@pytest.mark.parametrize("where", ["state", "account"])
@pytest.mark.parametrize("make", STAYS.values(), ids=STAYS.keys())
def test_what_the_run_could_not_remove_keeps_the_marker(tmp_path, where, make):
    (account := tmp_path / "account").mkdir()
    (tmp_path / "runs").mkdir()
    make(tmp_path / ("runs" if where == "state" else "account"))
    assert _drop(tmp_path, _Account(account))


@pytest.mark.parametrize("where", ["state", "account"])
@pytest.mark.parametrize("make", GOES.values(), ids=GOES.keys())
def test_what_a_run_keeps_on_purpose_lets_the_marker_go(tmp_path, where, make):
    (account := tmp_path / "account").mkdir()
    (tmp_path / "runs").mkdir()
    make(tmp_path / ("runs" if where == "state" else "account"))
    assert not _drop(tmp_path, _Account(account))


@pytest.mark.parametrize("kind", ["unlistable", "file", "dangling-link"])
def test_an_account_root_that_cannot_be_looked_at_keeps_the_marker(tmp_path, kind):
    root = tmp_path / "account"
    if kind == "unlistable":
        root.mkdir(mode=0o000)
    elif kind == "file":
        root.write_text("")
    else:
        root.symlink_to(tmp_path / "gone")
    try:
        assert _drop(tmp_path, _Account(root))
    finally:
        if kind == "unlistable":
            root.chmod(0o700)


def test_only_the_account_the_run_started_with_is_looked_at(tmp_path):
    (root := tmp_path / "account").mkdir()
    (root / f"{ATTEMPT}-v-v0.work").mkdir()
    assert _drop(tmp_path, _Account(root))
    assert not _drop(tmp_path, None)  # without it the state's run root alone is clean


def test_the_run_s_account_reaches_drop_marker(tmp_path, monkeypatch):
    """``_marked`` hands the account it is given to ``drop_marker``; it has no default."""
    seen = []
    monkeypatch.setattr(module, "drop_marker", lambda m, r, a, *c: seen.append(a))
    account = _Account(tmp_path / "account")
    with module._marked(Intake(tmp_path), ATTEMPT, account):
        pass
    assert seen == [account]
    with pytest.raises(TypeError):
        module._marked(Intake(tmp_path), ATTEMPT)  # type: ignore[call-arg]


@pytest.mark.parametrize("which", ["run", "private"])
def test_a_path_that_cannot_be_looked_at_keeps_the_marker(tmp_path, monkeypatch, which):
    """A run/ (or its private directory) whose lstat fails is not gone: "cannot see" never lets
    the marker go, nor ends the run with an error (review of bcb2c3e6)."""
    (account := tmp_path / "account").mkdir()
    private = _make(account, f"{TAG}.priv1", run=True)
    target, real = str(private / "run" if which == "run" else private), os.lstat

    def lstat(path, *args, **kwargs):
        if os.fspath(path) == target:
            raise PermissionError(13, "denied", target)
        return real(path, *args, **kwargs)

    monkeypatch.setattr(os, "lstat", lstat)
    assert _drop(tmp_path, _Account(account))

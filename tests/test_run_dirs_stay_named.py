"""#2264: a run whose ``.work`` checkout or private ``run/`` cannot be removed at its end keeps its
marker, so every later clean-up names the directory and tries again. Before, only that run's
ALERT named it: the marker went with the two clones."""

import shutil

import pytest
from verify_helpers import FIX, base_of, candidate

from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.verifier_account import VerifierAccountError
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


@pytest.mark.parametrize("how", ["too-deep", "read-only"])
@pytest.mark.parametrize("which", ["work", "run"])
@pytest.mark.parametrize(("files", "status"), RUNS)
def test_a_run_dir_that_stays_is_named_until_it_is_gone(
    project, state, monkeypatch, files, status, which, how
):
    hit: list = []
    with monkeypatch.context() as patch:
        _patch(patch, which, how, hit)
        out = _run(state, project, files)
        assert out["status"] == status, out  # the leftover does not change the run's own answer
        if not hit:
            pytest.skip(f"this run removes no {which} directory")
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


class _Intake:
    def __init__(self, tmp, account):
        self.run_root, self._account = tmp / "runs", account
        self.run_root.mkdir()

    def verifier_account(self):
        if isinstance(self._account, Exception):
            raise self._account
        return self._account


class _Account:
    def __init__(self, root):
        self.run_root = root


ATTEMPT = "a" + "0" * 16


def _drop(tmp_path, account) -> bool:
    marker = tmp_path / ATTEMPT
    marker.write_text("")
    drop_marker(marker, _Intake(tmp_path, account), tmp_path / "no-clone")
    return marker.exists()


def test_a_checkout_left_under_the_account_root_keeps_the_marker(tmp_path):
    (root := tmp_path / "account").mkdir()
    assert not _drop(tmp_path, _Account(root))  # nothing there: the marker goes
    (root / f"{ATTEMPT}-v-v0.work").mkdir()
    (tmp_path / "runs").rmdir()
    assert _drop(tmp_path, _Account(root))


def test_an_account_that_cannot_be_checked_keeps_the_marker(tmp_path):
    assert _drop(tmp_path, VerifierAccountError("not trusted"))

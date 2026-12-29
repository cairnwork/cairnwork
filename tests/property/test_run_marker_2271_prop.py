"""#2271 as a property over what a verify run leaves under its two run roots. When the run ends,
its marker stays exactly if something the run removes itself is still there: a ``.work`` checkout,
a clone, an index, or a private directory's ``run/``, under the state's run root or under the run
root of the account the run started with. A private directory kept without ``run/`` and another
attempt's directories let the marker go, and so does anything under an account root the run had no
account for. The leftovers do not change the run's answer."""

from __future__ import annotations

import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st
from verify_helpers import FIX, base_of, candidate, project  # noqa: F401  (project: a fixture)

from cairnwork import verify_candidate as module
from cairnwork.intake import Intake
from cairnwork.workspace import WorkspaceError


def _directory(name: str, *, run: bool = False, evidence: bool = False):
    def make(root: Path, attempt: str) -> None:
        path = root / name.format(attempt)
        path.mkdir()
        if run:
            (path / "run").mkdir()
        if evidence:
            (path / ".evidence").write_text("")

    return make


STAYS = {
    "work": _directory("{}-x-v1.work"),
    "private-run": _directory("{}-x-v0.priv1", run=True),
    "evidence-run": _directory("{}-x-v2.priv1", run=True, evidence=True),
    "clone": _directory("{}-x-v3"),
    "index": lambda root, attempt: (root / f"{attempt}.index").write_text(""),
    "tests-index": lambda root, attempt: (root / f"{attempt}.tests.index").write_text(""),
}
GOES = {
    "private-kept": _directory("{}-x-v4.priv1"),
    "evidence-kept": _directory("{}-v-v0.priv1", evidence=True),
    "other-attempt": lambda root, attempt: (root / f"a{'0' * 16}-x-v0.work").mkdir(),
}
PLANTS = st.lists(
    st.tuples(st.sampled_from(sorted(STAYS | GOES)), st.sampled_from(["state", "account"])),
    max_size=4,
    unique_by=lambda plant: plant[0],
)


@pytest.fixture
def commits(project):  # noqa: F811
    base = base_of(project)
    return project, base, candidate(project, base, {"src/calc.py": FIX})


@given(PLANTS, st.booleans())
@example([("work", "state")], False)  # a checkout that stayed
@example([("private-run", "account")], True)  # one under the account's run root
@example([("private-kept", "state"), ("evidence-kept", "account")], True)  # kept on purpose
@example([("clone", "account")], False)  # no account: its root is not this run's
def test_the_marker_stays_exactly_while_the_run_left_something(commits, plants, with_account):
    repo, base, cand = commits
    with pytest.MonkeyPatch.context() as patch, tempfile.TemporaryDirectory() as tmp:
        state, account_root = Path(tmp) / "state", Path(tmp) / "account"
        state.mkdir(mode=0o700)
        account_root.mkdir()
        (state / "config.json").write_text('{"verifier_account": false}')
        (state / "ACCEPTING").touch()
        account: Any = SimpleNamespace(python=None, run_root=account_root)
        patch.setattr(Intake, "verifier_account", lambda _self: account if with_account else None)
        patch.setattr(module, "precheck", lambda *_a: None)
        ran = []

        def judge(_intake, _task, _source, _specs, _candidate, _notary, result, ctx):
            """Stands in for the run: what it made and could not remove is there at its end."""
            ran.append(result.attempt_id)
            ctx.run_root.mkdir(exist_ok=True)
            for kind, where in plants:
                root = ctx.run_root if where == "state" else account_root
                (STAYS | GOES)[kind](root, result.attempt_id)
            raise WorkspaceError("stand-in")

        patch.setattr(module, "_judge", judge)
        out = module.verify_candidate(
            Intake(state), repo=repo, base=base, candidate=cand, allowed_files=("src/calc.py",),
            verifiers=(("v", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),),
        )  # fmt: skip

        left = [k for k, where in plants if k in STAYS and (where == "state" or with_account)]
        names = sorted(path.name for path in (state / "verify-runs").iterdir())
        markers = [n for n in names if not n.endswith(".root")]  # .root: a marker's sidecar (#2276)
        assert set(names) - set(markers) <= {f"{m}.root" for m in markers}, names
        assert (out["status"], out["attempt_id"]) == ("REFUSED", ran[0]), out
        assert markers == (ran if left else []), f"left {left}, markers {markers}"

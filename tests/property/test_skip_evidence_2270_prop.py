"""#2270 as a property: environment skips excuse only runs with no sign of being unclean.

tests/test_skip_evidence.py states this by example (one run, one fixed value per sign, base skips
handed in). Here the signs and their values are generated, over several verifiers, on either the
candidate side or the one base run that raise_for_env_skips makes, using real VerifierRun records.
"""

from __future__ import annotations

import os
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import inv_profiles  # noqa: F401  (loads the default / deep hypothesis profile)
from f11_common import _GIT_ENV, _git, _repo
from hypothesis import given
from hypothesis import strategies as st

from cairnwork import skip_evidence
from cairnwork.core_request import VerifierObservation
from cairnwork.deferred_tests import BaseUncomparable
from cairnwork.verifier_run import VerifierRun

_NODE = "tests/test_a.py::test_a"
_TEXT = st.lists(st.text(min_size=1, max_size=30), min_size=1, max_size=3).map(tuple)
_SIGNS: dict[str, st.SearchStrategy[Any]] = {
    "returncode": st.one_of(st.none(), st.integers(-64, 255).filter(bool)),
    "recorded": st.just(False),
    "timed_out": st.just(True),
    "mutated": _TEXT,
    "survivors": st.integers(1, 10_000),
    "forged": _TEXT,
    "log_too_big": st.just(True),
    "report_too_big": st.just(True),
}
_DIRT = st.sets(st.sampled_from(sorted(_SIGNS)), min_size=1).flatmap(
    lambda names: st.fixed_dictionaries({name: _SIGNS[name] for name in sorted(names)})
)


def _run(root: Path, name: str, verifier: str, reason: str, dirt: dict[str, Any]) -> VerifierRun:
    private = root / name
    private.mkdir()
    log = private / "verifier.log"
    log.write_text("")
    values: dict[str, Any] = {
        "spec": SimpleNamespace(verifier_id=verifier, collect_only=False),
        "returncode": 0,
        "timed_out": False,
        "mutated": (),
        "log_path": log,
        "observation": VerifierObservation(verifier, "log", "sha256:0", True),
        "outcomes": {_NODE: "skipped"},
        "skips": {_NODE: ("marker", reason)},
        "recorded": True,
        "collected": (_NODE,),
        "collection_finished": True,
    }
    values.update(dirt)
    return VerifierRun(**values)


@given(
    reasons=st.lists(st.sampled_from(skip_evidence.ENV_SKIP_REASONS), min_size=1, max_size=3),
    side=st.sampled_from(["neither", "candidate", "base"]),
    base_run_needed=st.booleans(),
    data=st.data(),
)
def test_environment_skips_excuse_only_clean_runs(
    reasons: list[str], side: str, base_run_needed: bool, data: st.DataObject
) -> None:
    """UNCOMPARABLE from environment skips means every candidate run, and every base run its
    skips are compared with, is clean (in particular has no forged bytecode, #2270)."""
    if side == "base":
        base_run_needed = True
    dirt: dict[int, dict[str, Any]] = {}
    if side != "neither":
        picked = data.draw(st.sets(st.integers(0, len(reasons) - 1), min_size=1), label="which")
        dirt = {i: data.draw(_DIRT, label=f"dirt {i}") for i in sorted(picked)}

    with tempfile.TemporaryDirectory(prefix="skip-2270-") as temp, patch.dict(os.environ, _GIT_ENV):
        root = Path(temp)
        repo = _repo(root)
        base = _git(repo, "rev-parse", "HEAD")
        (repo / "src" / "a.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "judged")
        judged = _git(repo, "rev-parse", "HEAD")

        def runs(label: str) -> list[VerifierRun]:
            return [
                _run(root, f"{label}{i}", f"v{i}", why, dirt.get(i, {}) if side == label else {})
                for i, why in enumerate(reasons)
            ]

        candidate, base_runs = runs("candidate"), runs("base")
        recorded = None
        if not base_run_needed:  # the deferred-test base run already recorded the skips
            recorded = _Recorded(
                {r.spec.verifier_id: r.skips for r in base_runs},
                {r.spec.verifier_id: r.collected for r in base_runs},
            )
        calls: list[str] = []

        def base_run(_ctx: Any, commit: str, *_a: Any, **_kw: Any) -> list[VerifierRun]:
            calls.append(commit)
            return base_runs

        task = SimpleNamespace(repo=repo, base_commit=base)
        code = None
        with patch.object(skip_evidence, "run_verifiers", base_run):
            try:
                skip_evidence.raise_for_env_skips(
                    candidate, task, judged, recorded, (), True,
                    (SimpleNamespace(attempt_id="a"), ()),
                )  # fmt: skip
            except BaseUncomparable as raised:
                code = raised.comparison.code

    assert code == ("TESTS_SKIPPED_ENVIRONMENT" if side == "neither" else None), (side, dirt)
    # an unclean candidate run is FAILED as it is: no base run is spent on it
    assert calls == ([base] if base_run_needed and side != "candidate" else []), (side, dirt)


class _Recorded(tuple):  # type: ignore[type-arg]
    """The test_files of a deferred-test run: no file names, the base run's skips and node ids."""

    def __new__(cls, skips: dict[str, Any], nodes: dict[str, Any]) -> _Recorded:
        self = super().__new__(cls)
        self.base_skips, self.base_nodes = skips, nodes  # type: ignore[attr-defined]
        return self

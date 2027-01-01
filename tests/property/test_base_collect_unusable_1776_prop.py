"""#1776 (Refs #1768) as a property. The base file compare never passes on a collect run that says
nothing about files: it is UNCOMPARABLE ``P2P_BASE_COLLECT_UNUSABLE`` even when the ids it lists
cover every counted file. A readable run is not refused for a counted module it took no test from
when that module holds none. The base is a real git commit; only the pytest run is faked."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import collect_parity, p2p_collect
from cairnwork.deferred_tests import BaseUncomparable

_SELECTED = "tests/test_selected.py"
_HELPER = "tests/test_helpers.py"
# each one alone makes the run unreadable
_SPOILS: dict[str, dict[str, Any]] = {
    "not run": {"returncode": None},
    "forged": {"forged": True},
    "timeout": {"timed_out": True},
    "survivors": {"survivors": 1},
    "mutated": {"mutated": ("tests/test_selected.py",)},
    "report over cap": {"report_too_big": True},
    "log over cap": {"log_too_big": True},
    "not recorded": {"recorded": False},
    "unfinished": {"collection_finished": False},
    "ran tests": {"outcomes": {"x": "passed"}},
    "collect error": {"collect_errors": (_SELECTED,)},
    "bad exit": {"returncode": 2},
}
_CLEAN: dict[str, Any] = dict(
    returncode=0, forged=False, timed_out=False, survivors=0, mutated=(), report_too_big=False,
    log_too_big=False, recorded=True, collection_finished=True, outcomes={}, collect_errors=(),
    collect_skipped=(),
)  # fmt: skip


def _git(repo: Path, *args: str) -> str:
    config = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    argv = ["git", "-C", str(repo), *config, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def _compare(changes: dict[str, Any]) -> str:
    """The P2P test-commit side over a base whose collect run lists only the selected file, with
    ``changes`` on the run record: "passed", or the code of the refusal."""
    with tempfile.TemporaryDirectory() as made:
        repo = Path(made, "repo")
        (repo / "tests").mkdir(parents=True)
        (repo / _SELECTED).write_text("def test_kept():\n    pass\n")
        (repo / _HELPER).write_text("def build():\n    return 1\n")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        task = SimpleNamespace(repo=repo, base_commit=base, test_commit=base, test_roots=("tests",))
        nodes = (f"{_SELECTED}::test_kept",)
        logs = Path(made, "logs")
        logs.mkdir()
        fields = {**_CLEAN, "collected": nodes, **changes}
        run = SimpleNamespace(log_path=str(logs / "collect.log"), **fields)
        run.spec = SimpleNamespace(collect_only=True)
        got = SimpleNamespace(
            ids=frozenset(nodes), exposed=(), unusable="", error_files=(), skipped_files=()
        )

        def sides(before, after, *_args, **_kwargs):
            return SimpleNamespace(
                base_ids=before, test_ids=after, removed=frozenset(), dropped=frozenset()
            )

        with (
            mock.patch.object(
                collect_parity, "run_verifiers", lambda *_a, **_k: (run,), create=True
            ),
            mock.patch.object(p2p_collect, "_present", lambda *_a: (_SELECTED,)),
            mock.patch.object(p2p_collect, "_collect", lambda *_a: got),
            mock.patch.object(p2p_collect, "classify", sides),
        ):
            try:
                p2p_collect.collected_side(
                    task, (_SELECTED,), {nodes[0]: "passed"}, (), object(), 1, "attempt"
                )
            except BaseUncomparable as exc:
                return exc.comparison.code
        return "passed"


@given(st.sets(st.sampled_from(sorted(_SPOILS)), min_size=1, max_size=3))
@example({"timeout"})  # the bug: the base run's files were never read at all
@example({"not recorded"})
@example({"collect error"})
@example({"bad exit"})
def test_an_unreadable_base_collect_is_never_a_pass(spoils):
    changes: dict[str, Any] = {}
    for name in sorted(spoils):
        changes.update(_SPOILS[name])
    assert _compare(changes) == "P2P_BASE_COLLECT_UNUSABLE", spoils


@given(st.sampled_from([0, 5]), st.booleans())
@example(0, False)
def test_a_readable_run_does_not_refuse_a_module_that_holds_no_test(returncode, skipped):
    changes = {"returncode": returncode, "collect_skipped": (_HELPER,) if skipped else ()}
    assert _compare(changes) == "passed", changes

"""Publication, intake, attestation and P2P fixes judged through what both revisions share
(07fb9dda2b #61, ef8092fc64 #76, 896cf51112 #750, eae2b8a1cc #285 and #287). Names that only a
later revision has are not used, so the parent fails an assertion, not an import or a signature.
"""

# ruff: noqa: F811

from __future__ import annotations

import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from conftest import commit_change, git
from parent_shim_kit import call_named, run_record
from test_issue_runner import FakeGitHub, _git_without_credentials, issue, setup  # noqa: F401

import cairnwork.issue_runner as runner
from cairnwork.intake import Intake


class _AnyFindPr(FakeGitHub):
    def find_pr(self, *args: Any, **kwargs: Any) -> str:  # its signature changed over time
        return ""


@pytest.mark.parametrize("content", ["x = 7\n", "x = 2\ny = 3\n"])
def test_a_candidate_other_than_the_notarized_one_opens_no_pr(setup, monkeypatch, content):
    from test_f06_parent_shims_b import _completed, _notarize

    github = _AnyFindPr([issue()])
    clone = setup["clone"]
    taken = runner.take(setup["intake"], github, clone)[0]
    git(clone, "checkout", "-q", "--detach")  # candidates stay off the mirror's main
    try:
        notarized = commit_change(clone, {"src/calc.py": "x = 10\n"})
        _notarize(setup, taken, notarized)
        other = commit_change(clone, {"src/calc.py": content})
        monkeypatch.setattr(Intake, "status", _completed(taken, other))
        monkeypatch.setattr(runner, "_git", _git_without_credentials)
        out = runner.settle(setup["intake"], github, clone)
    finally:
        git(clone, "checkout", "-q", "main")
    assert github.prs == [], out
    assert git(setup["origin"], "for-each-ref", "refs/heads/cairnwork") == ""


def _run(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True)


@pytest.mark.parametrize(
    "widen", ["wildcard-refspec", "other-refspec", "extra-remote-branch", "extra-local-branch"]
)
def test_a_mirror_that_holds_or_fetches_more_than_main_is_refused(tmp_path, monkeypatch, widen):
    origin, clone = tmp_path / "origin", tmp_path / "clone"
    origin.mkdir()
    _run(origin, "init", "-q", "-b", "main")
    _run(origin, "-c", "user.name=t", "-c", "user.email=t@e", "commit", "-q",
         "--allow-empty", "-m", "one")  # fmt: skip
    _run(tmp_path, "clone", "-q", "--single-branch", "--branch", "main", str(origin), str(clone))
    monkeypatch.setattr(
        runner, "_verify_origin", lambda *_a: "https://github.com/o/r.git", raising=False
    )
    monkeypatch.setattr(runner, "_git", _git_without_credentials)
    github = SimpleNamespace(repo="o/r", issues=lambda _label: [])
    take: Any = runner.take  # stand-ins: with no queued Issue neither intake nor client is used
    assert take(None, github, clone) == []  # control: the single-branch mirror is taken
    if widen == "wildcard-refspec":
        _run(clone, "config", "remote.origin.fetch", "+refs/heads/*:refs/remotes/origin/*")
    elif widen == "other-refspec":
        _run(clone, "config", "--add", "remote.origin.fetch",
             "+refs/heads/dev:refs/remotes/origin/dev")  # fmt: skip
        _run(origin, "branch", "dev")
    else:
        ref = "refs/remotes/origin/hidden" if "remote" in widen else "refs/heads/hidden"
        _run(clone, "update-ref", ref, "HEAD")
    try:
        take(None, github, clone)
        got = "taken"
    except RuntimeError as exc:
        got = str(exc).split(":", 1)[0]
    assert got == "LINEAGE_MIRROR_NOT_SINGLE_BRANCH"


@pytest.mark.parametrize(("field", "value"), [("http_status", 599), ("status", "changed-between")])
def test_a_notary_row_that_changes_between_the_two_reads_is_not_signed(
    tmp_path, monkeypatch, field, value
):
    import dataclasses

    from test_f05_fixtures import _notarized_row, _verify

    from cairnwork.notary import Notary
    from cairnwork_attest.record import RecordMalformed
    from tests.attest import binding_helpers

    real = binding_helpers.overlay_tree

    def overlay(repo, head, tests, paths, index, deleted=()):  # older src takes no ``deleted``
        extra = (deleted,) if deleted else ()
        return real(repo, head, tests, paths, index, *extra)

    monkeypatch.setattr(binding_helpers, "overlay_tree", overlay)
    state, run = _notarized_row(tmp_path)
    assert _verify(state, run) is not None  # control: an unchanged row is signed
    original = Notary.verdict

    def second_read_differs(self, *args, **kwargs):
        verdict = original(self, *args, **kwargs)
        return dataclasses.replace(verdict, **{field: value}) if verdict is not None else verdict

    monkeypatch.setattr(Notary, "verdict", second_read_differs)
    try:
        _verify(state, run)
        got = "signed"
    except RecordMalformed as exc:
        got = str(exc)
    assert f"differs between the two reads: {field}" in got


@pytest.mark.parametrize(("field", "value", "why"), [
    ("survivors", 1, "base-probe-survivors"),
    ("mutated", ("a.txt",), "base-probe-mutated"),
])  # fmt: skip
def test_a_base_probe_that_is_not_clean_is_unusable(tmp_path, field, value, why):
    from cairnwork import p2p

    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "run.log").write_text("probe\n")
    record = run_record(
        str(logs / "run.log"), collected=("t.py::t",), outcomes={"t.py::t": "passed"},
        **{field: value},
    )  # fmt: skip

    class Context(tuple):  # the older signature indexes it, the newer one reads attributes
        run_root, python, account = tmp_path, None, None

    ctx = Context((None, None))
    task = SimpleNamespace(
        repo=Path("."), base_commit="b", test_commit="", attempt_id="a", import_paths=()
    )
    with patch.object(p2p, "run_verifiers", lambda *a, **k: (record,)):
        got = call_named(
            p2p._probe, task=task, files=("tests/test_x.py",), run_root=tmp_path,
            result=SimpleNamespace(attempt_id="a", logs=[]), verifying=ctx, ctx=ctx, budget=1,
        )  # fmt: skip
    assert got == (None, why)


@pytest.mark.parametrize("names", [["b", "a"], ["test_z", "test_m", "test_a"]])
def test_p2p_targets_keep_the_order_the_base_ran_them_in(names):
    from cairnwork import p2p

    outcomes = {f"tests/{name}.py::test_ok": "passed" for name in names}
    older: Any = p2p  # the private name the parent and the fix have
    fn = getattr(p2p, "passing_targets", None) or older._passing_targets
    found = fn(outcomes)
    targets = found[0] if found and isinstance(found[0], tuple) else found
    assert tuple(targets) == tuple(f"tests/{name}.py" for name in names)

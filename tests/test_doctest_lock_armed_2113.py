"""#2113: when the runtime doctest lock is armed (``doctest_lock_armed``), and that a verifier run
carries it only when it is a candidate run."""

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from test_candidate_doctest_redesign_2044 import ADD, PKG  # noqa: E402
from test_candidate_stdlib_root_1829 import _git, _write  # noqa: E402

from cairnwork import verifiers  # noqa: E402
from cairnwork.candidate_doctest_signal import doctest_lock_armed  # noqa: E402


def _commits(tmp_path, cand):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    _write(repo, PKG)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    first = _git(repo, "rev-parse", "HEAD")
    _write(repo, cand)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "candidate")
    return repo, first, _git(repo, "rev-parse", "HEAD")


def test_a_stdlib_named_add_arms_the_lock(tmp_path):
    repo, first, last = _commits(tmp_path, ADD)
    assert doctest_lock_armed(repo, first, last)


def test_a_change_without_a_stdlib_named_member_does_not_arm_it(tmp_path):
    repo, first, last = _commits(tmp_path, {"pkg/helper_mod.py": "X = 1\n"})
    assert not doctest_lock_armed(repo, first, last)


def test_an_unreadable_change_set_arms_it(tmp_path):
    repo, first, _last = _commits(tmp_path, ADD)
    assert doctest_lock_armed(repo, first, "0" * 40)


def test_a_missing_base_arms_it(tmp_path):
    repo, _first, last = _commits(tmp_path, {"pkg/helper_mod.py": "X = 1\n"})
    assert doctest_lock_armed(repo, None, last)


@pytest.mark.parametrize("label", [True, False])
def test_only_candidate_runs_carry_the_lock(tmp_path, monkeypatch, label):
    repo, first, last = _commits(tmp_path, ADD)
    seen = []
    ctx = SimpleNamespace(
        repo=repo, base_commit=first, hash_seed="1", import_paths=(), account=None, attempt_id=""
    )
    monkeypatch.setattr(
        verifiers.pytest_config, "verifier_settings", lambda *a: SimpleNamespace(pythonpath=())
    )
    monkeypatch.setattr(verifiers, "verifier_interpreter", lambda _ctx: "python")
    monkeypatch.setattr(verifiers, "_run_all", lambda batch, specs, run_id: seen.append(batch))
    verifiers.run_verifiers(cast(Any, ctx), last, (), "r", label_candidate=label)
    assert [b.doctest_lock for b in seen] == [label]

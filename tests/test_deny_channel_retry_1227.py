"""#1227: the retry in ``_caught_denial`` must not break on git. Stand-ins replace the macOS
sandbox runs, so this runs on any platform; the real git helpers (make_test_commit) are kept."""

import json
from types import SimpleNamespace
from typing import Any

import pytest
import test_deny_channel_sandbox as deny
from conftest import commit_change
from deny_raw import Streams
from test_deferred_tests import make_test_commit


def _install(monkeypatch, repo, outcomes):
    """Fake the two sandbox runs. The evidence run commits into the repo it is handed, like
    ``deny._run`` does; each attempt takes the next outcome (True = the denial was recorded)."""
    seen: list[Any] = []

    def run_cli(project, state, tests, files):
        make_test_commit(
            project, {"tests/test_regression.py": tests}
        )  # real git, as the real helper
        hit = outcomes[len(seen)]
        mark = ": DENIED: x" if hit else ": CLEAN: x"
        logs = ["base deny evidence 1" + mark, "second base deny evidence 2 -s/ x"]
        return 0, {"status": "VERIFIED", "logs": logs}

    def run(repo_arg, tmp_path, test, deny_flag=True, account=None):
        commit_change(repo_arg, {"tests/test_d.py": test})
        hit = outcomes[len(seen)]
        seen.append(repo_arg)
        denials = {deny.HIT} if hit else set()
        return SimpleNamespace(deny_evidence="DENIED: x", deny_denials=denials)

    monkeypatch.setattr(deny, "run_cli", run_cli)
    monkeypatch.setattr(deny, "_run", run)
    return seen


def test_a_missed_denial_is_retried_once_and_the_retry_can_pass(monkeypatch, repo, tmp_path):
    seen = _install(monkeypatch, repo, [False, True])
    deny._caught_denial(repo, tmp_path / "state", repo, tmp_path, deny.CAUGHT)
    assert len(seen) == 2


def test_a_second_miss_still_fails(monkeypatch, repo, tmp_path):
    seen = _install(monkeypatch, repo, [False, False])
    with pytest.raises(AssertionError):
        deny._caught_denial(repo, tmp_path / "state", repo, tmp_path, deny.CAUGHT)
    assert len(seen) == 2


TAG = "cwvtag-" + "a" * 16


def _failing(repo, tmp_path, monkeypatch, line):
    """The message when the CLI run says ``line`` and the evidence run never lists the denial,
    although a tagged line about it is in the evidence run's stream."""
    empty = SimpleNamespace(deny_denials=frozenset(), deny_evidence="evidence run summary")
    monkeypatch.setattr(deny, "_verified", lambda *_a: (line,))
    monkeypatch.setattr(deny, "_run_evidence", lambda *_a: empty)
    streams = Streams()
    message = f"Sandbox: python3(7) deny(1) file-read-data {deny.DENIED}\n{TAG}"
    streams.kept.append((TAG, (json.dumps({"eventMessage": message}) + "\n").encode()))
    with pytest.raises(AssertionError) as failed:
        deny._caught_denial(repo, tmp_path / "state", repo, tmp_path, deny.CAUGHT, streams)
    return str(failed.value)


def test_a_miss_of_the_cli_run_is_not_explained_by_another_run(repo, tmp_path, monkeypatch):
    """The CLI judges its stream in its own process: what was kept here says nothing about it."""
    text = _failing(repo, tmp_path, monkeypatch, "base deny evidence v: CLEAN: x")
    assert "CLEAN: x" in text and "ARRIVED" not in text and TAG not in text


def test_a_miss_of_the_evidence_run_shows_its_raw_lines(repo, tmp_path, monkeypatch):
    text = _failing(repo, tmp_path, monkeypatch, "base deny evidence v: DENIED: x")
    assert "evidence run summary" in text and "ARRIVED with the run's tag" in text and TAG in text


def test_a_recorded_denial_passes_with_streams(repo, tmp_path, monkeypatch):
    seen = SimpleNamespace(deny_denials=frozenset({deny.HIT}), deny_evidence="DENIED: x")
    monkeypatch.setattr(deny, "_verified", lambda *_a: ("base deny evidence v: DENIED: x",))
    monkeypatch.setattr(deny, "_run_evidence", lambda *_a: seen)
    deny._caught_denial(repo, tmp_path / "state", repo, tmp_path, deny.CAUGHT, Streams())

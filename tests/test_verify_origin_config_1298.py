"""The verify CLI takes the deferred tests' origin only from the verifier's state config."""

import json
from types import SimpleNamespace
from typing import Any

import pytest
import verify_helpers
from conftest import git
from test_deferred_tests import CHECK, REGRESSION, make_test_commit
from verify_helpers import FIX, candidate, make_mirror, verify

from cairnwork import gitprobe
from cairnwork.intake_request import IntakeRefused
from cairnwork.verify_candidate_checks import require_test_source

TC = "a" * 40


@pytest.mark.sandbox
@pytest.mark.parametrize("configured", [False, True])
def test_the_verify_cli_needs_origin_url_in_state_config(
    project, state, tmp_path, monkeypatch, configured
):
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    config = {"verifier_account": False, "mirror": str(make_mirror(project, tmp_path))}
    if configured:
        config["origin_url"] = git(project, "remote", "get-url", "origin")
    (state / "config.json").write_text(json.dumps(config))
    cand = candidate(project, base, {"src/calc.py": FIX})
    monkeypatch.setattr(verify_helpers, "configure_origin", lambda *_: None)
    args = ("--test-commit", test_commit)
    code, out = verify(state, project, base, cand, *args, tests=(" ".join(CHECK[0][1]),))
    if configured:
        assert code == 0 and out["status"] == "VERIFIED", json.dumps(out)
        return
    # #2042: a setup fault, refused before the burn: no verdict on the candidate, tests unused
    assert code == 2 and out["error"] == "TEST_ORIGIN_NOT_CONFIGURED", json.dumps(out)
    assert "status" not in out and "verified" not in out and out["tests_consumed"] is False
    assert "no verifier-owned origin" in json.dumps(out)
    assert "import-tests" in json.dumps(out) and "origin_url" in json.dumps(out)  # #1781
    assert "add(" not in json.dumps(out)  # nothing of the hidden test is shown
    config["origin_url"] = git(project, "remote", "get-url", "origin")
    (state / "config.json").write_text(json.dumps(config))
    code, out = verify(state, project, base, cand, *args, tests=(" ".join(CHECK[0][1]),))
    assert code == 0 and out["status"] == "VERIFIED", json.dumps(out)  # same commit still usable


class _Store:
    def __init__(self, held: bool, required: bool = False) -> None:
        self.held, self.required, self.checked = held, required, []

    def has(self, sha: str) -> bool:
        return self.held

    def require_imported(self, sha: str) -> None:
        self.checked.append(sha)


def _task(origin: Any, store: Any) -> Any:
    return SimpleNamespace(test_commit=TC, origin_url=origin, test_store=store)


@pytest.mark.parametrize(
    ("origin", "store"),
    [("https://example.invalid/r.git", None), ("/srv/r.git", _Store(False)), (None, _Store(True))],
)
def test_a_test_commit_with_a_source_is_let_through(origin, store, monkeypatch):
    monkeypatch.setattr(gitprobe, "origin_reachable", lambda *_: True)  # #2042: no network here
    require_test_source(_task(origin, store))  # origin configured, or the tests imported
    assert store is None or store.checked == [TC]  # the strict-store check still runs first


@pytest.mark.parametrize("store", [None, _Store(False)])
def test_no_origin_and_no_import_is_refused_before_the_burn(store):
    with pytest.raises(IntakeRefused) as refused:
        require_test_source(_task(None, store))
    assert refused.value.code == "TEST_ORIGIN_NOT_CONFIGURED"
    assert "origin_url" in refused.value.detail and "import-tests" in refused.value.detail

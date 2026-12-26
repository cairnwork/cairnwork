"""A strict store that is unsafe, or a state dir the sandbox masks, is refused before the deferred
tests are burned (bug commit b5fa90089b, #337 and #324)."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.deferred_store import DeferredStore
from cairnwork.deferred_tests import TestCommitRejected

PROP = settings(max_examples=25, deadline=None, derandomize=True)
# masked by both backends
MASKED = [".ssh", ".aws", ".config", ".docker", ".kube", ".claude", ".codex", ".local/state"]


@PROP
@given(mode=st.integers(1, 0o77), sha=st.from_regex(r"\A[0-9a-f]{40}\Z"))
def test_a_strict_store_others_can_reach_is_refused_even_when_it_holds_the_commit(mode, sha):
    with tempfile.TemporaryDirectory() as tmp:
        store = Path(tmp) / "deferred-tests"
        store.mkdir(mode=0o700)
        (store / f"{sha}.bundle").write_bytes(b"x")
        DeferredStore(store, True).require_imported(sha)  # control: the safe store passes
        store.chmod(0o700 | mode)
        with pytest.raises(TestCommitRejected) as caught:
            DeferredStore(store, True).require_imported(sha)
        assert caught.value.code == "TEST_STORE_UNSAFE"


def _git(repo: Path, *args: str) -> None:
    import subprocess

    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


@pytest.mark.parametrize("masked", MASKED)
@settings(max_examples=1, deadline=None, derandomize=True)
@given(below=st.from_regex(r"\A[a-z]{1,8}(/[a-z]{1,8})?\Z"))
def test_a_state_under_a_masked_home_path_is_refused_before_burning(masked, below):
    # imported here: they need names an old parent lacks, which must not break the store test
    from test_deferred_tests import CHECK, REGRESSION, make_test_commit
    from verify_helpers import FIX, candidate, verify

    with tempfile.TemporaryDirectory() as tmp, pytest.MonkeyPatch.context() as patch:
        root = Path(tmp).resolve()
        home, repo = root / "home", root / "repo"
        home.mkdir()
        patch.setenv("HOME", str(home))
        (repo / "src").mkdir(parents=True)
        (repo / "tests").mkdir()
        (repo / "src/calc.py").write_text("def add(a, b):\n    return a + b + 1\n")
        (repo / "tests/conftest.py").write_text(
            "import sys, pathlib\n"
            "sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\n"
        )
        _git(repo, "init", "-q", "-b", "main")
        _git(repo, "config", "user.email", "t@e")
        _git(repo, "config", "user.name", "t")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base, sha = make_test_commit(repo, {"tests/test_regression.py": REGRESSION})
        state = home / masked / below
        state.mkdir(parents=True, mode=0o700)
        (state / "config.json").write_text(json.dumps({"verifier_account": False}))
        (state / "ACCEPTING").touch()
        cand = candidate(repo, base, {"src/calc.py": FIX})
        code, out = verify(
            state, repo, base, cand, "--test-commit", sha, tests=(" ".join(CHECK[0][1]),)
        )
        assert (code, out.get("error")) == (2, "STATE_UNDER_SANDBOX_MASK"), out
        assert not (state / "verify-used-tests" / sha).exists()  # not burned

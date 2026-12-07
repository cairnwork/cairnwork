"""F16 (two early UNTESTED commits): public-entry property tests, parent red / main green.

1caeb0da7f  (#1688) a rejected hidden test commit reaches the author as its code and a count:
            whatever name or text the test commit carries never appears in the verify output.
d745f2c322  (#175)  the attest Statement's ``test_source`` is the mode the run journaled
            (TEST_SOURCE row), never what config.json says at statement time; no row -> "none".
            The parent has no ``test_source`` at all, and its journal refuses a TEST_SOURCE phase;
            under PROP_PARENT_MODE=1 the row is simply not journaled there (nothing to journal
            it to), so the parent is red because the Statement carries no mode.
"""

from __future__ import annotations

import contextlib
import io
import json
import os
import sqlite3
import subprocess
import tempfile
from pathlib import Path

import pytest
from hypothesis import Phase, given, settings
from hypothesis import strategies as st

PARENT = os.environ.get("PROP_PARENT_MODE") == "1"
GIT_ENV = {
    **os.environ,
    "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@e",
    "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@e",
}  # fmt: skip


def _git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=GIT_ENV
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str = "c") -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


# --- 1caeb0da7f: a rejected hidden test commit names nothing -------------------------------

CANARY = st.from_regex(r"[A-Z][A-Za-z]{7,12}[0-9]{3}", fullmatch=True)
KINDS = {
    "scope": (lambda m: {f"tests/{m}dir/setup.cfg": "[x]\n"}, "TEST_COMMIT_SCOPE"),
    "unparsable": (
        lambda m: {f"tests/test_{m}.py": f"def {m}(:\n"},
        "TEST_COMMIT_UNPARSABLE",
    ),
}


def _hidden_run(root: Path, files: dict[str, str]) -> dict:
    """Run the real verify CLI with the rejected files as a hidden test commit."""
    from cairnwork.verify_cli import main

    project = root / "project"
    project.mkdir()
    _git(project, "init", "-q", "-b", "main")
    base = _commit(
        project,
        {
            "src/calc.py": "def add(a, b):\n    return a + b + 1\n",
            "tests/conftest.py": "import sys, pathlib\n"
            "sys.path.insert(0, str(pathlib.Path(__file__).parent.parent / 'src'))\n",
            "tests/test_calc.py": "from calc import add\n"
            "def test_add():\n    assert add(2, 3) == 5\n",
        },
        "base",
    )
    origin = root / "origin.git"
    _git(root, "clone", "-q", "--bare", str(project), str(origin))
    _git(project, "remote", "add", "origin", str(origin))
    work = root / "author"
    _git(root, "clone", "-q", str(origin), str(work))
    _git(work, "checkout", "-q", "--detach", base)
    test_commit = _commit(work, files, "tests")
    _git(work, "push", "-q", "origin", f"{test_commit}:refs/heads/tests-{test_commit[:8]}")
    _git(project, "checkout", "-q", "--detach", base)
    cand = _commit(project, {"src/calc.py": "def add(a, b):\n    return a + b\n"}, "fix")
    _git(project, "branch", f"c-{cand[:8]}", cand)
    _git(project, "checkout", "-q", "main")
    state = root / "state"
    state.mkdir(mode=0o700)
    (state / "config.json").write_text(
        json.dumps({"verifier_account": False, "origin_url": str(origin)})
    )
    (state / "ACCEPTING").touch()
    argv = [
        "--state", str(state), "run",
        "--repo-path", str(project), "--base", base, "--candidate", cand,
        "--allowed-file", "src/calc.py",
        "--verifier", "python3 -m pytest -q tests/test_calc.py",
        "--test-commit", test_commit,
    ]  # fmt: skip
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        try:
            main(argv)
        except SystemExit:
            pass
    try:
        return json.loads(buf.getvalue())
    except ValueError:
        pytest.fail(f"verify CLI gave no JSON: {buf.getvalue()[-300:]}")


@settings(max_examples=20, deadline=None, phases=(Phase.explicit, Phase.generate))
@given(kind=st.sampled_from(sorted(KINDS)), mark=CANARY)
def test_1caeb0_rejected_hidden_test_commit_shows_code_and_count_only(kind, mark):
    make, code = KINDS[kind]
    with tempfile.TemporaryDirectory() as tmp:
        out = _hidden_run(Path(tmp), make(mark))
    author_text = json.dumps(
        {k: v for k, v in out.items() if k not in ("binding", "replay_set")}, sort_keys=True
    )
    assert out.get("verified") is False, out
    assert str(out.get("reason", "")).startswith(code), (kind, out.get("reason"))
    assert mark not in author_text, (kind, out.get("reason"))
    assert out["reason"] == f"{code}: 1 refusal (detail withheld)", out["reason"]


# --- d745f2c322: the Statement's test_source is the journaled mode ------------------------


def _statement_predicate(root: Path, mode: str | None, config: str | None) -> dict:
    from cairnwork.journal import Journal
    from cairnwork_attest.cli import main
    from tests.attest.test_attest_cli import setup_cli_fixture

    repo = root / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    # setup_cli_fixture commits via tests/conftest.git (plain os.environ): give the repo its own
    # identity so a runner without global user.name/email (CI) does not exit 128.
    _git(repo, "config", "user.name", "t")
    _git(repo, "config", "user.email", "t@e")
    _commit(repo, {"README": "x\n", "src/a.py": "x = 1\n"}, "base")
    state = root / "state"
    candidate = setup_cli_fixture(state, repo)
    journal = Journal(state / "journal.sqlite")
    journal.record("task-1", "a1", "DISPATCHED")
    if mode is not None:
        try:
            journal.record("task-1", "a1", "TEST_SOURCE", mode)
        except (sqlite3.Error, ValueError):
            if not PARENT:
                raise  # the parent's journal has no such phase; main must accept it
    if config is not None:
        (state / "config.json").write_text(config, encoding="utf-8")
    out = root / "statement.json"
    args = ["statement", "--state", str(state), "--task-id", "task-1", "--attempt-id", "a1"]
    assert main([*args, "--candidate", candidate, "--out", str(out)]) == 0
    return json.loads(out.read_text(encoding="utf-8"))["predicate"]


CONFIGS = st.one_of(
    st.none(),
    st.sampled_from(["bundle", "auto", "none", "other"]).map(
        lambda v: json.dumps({"test_source": v})
    ),
    st.just("{}"),
)


@settings(max_examples=20, deadline=None, phases=(Phase.explicit, Phase.generate))
@given(mode=st.sampled_from(["bundle", "auto"]), config=CONFIGS)
def test_d745f2_statement_records_the_journaled_mode_not_the_config(mode, config):
    with tempfile.TemporaryDirectory() as tmp:
        pred = _statement_predicate(Path(tmp), mode, config)
    assert pred.get("test_source") == mode, (mode, config, pred.get("test_source"))


@settings(max_examples=10, deadline=None, phases=(Phase.explicit, Phase.generate))
@given(config=CONFIGS)
def test_d745f2_no_journal_row_means_none_whatever_the_config_says(config):
    with tempfile.TemporaryDirectory() as tmp:
        pred = _statement_predicate(Path(tmp), None, config)
    assert pred.get("test_source") == "none", (config, pred.get("test_source"))

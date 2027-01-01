"""#1774 (#986 AC7, Refs #1767) as a property. The base run that records fixture names reads every
base test file under a changed conftest's directory, not only the files the test commit changes,
so a name a sibling file requests is recorded. A directory the conftest does not govern is left
out. When the base tree is over the cap, or that run gives no names, the run of the changed files
still follows. The base is a real git commit; only the pytest run is faked."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import assume, example, given
from hypothesis import strategies as st

from cairnwork import base_fixture_names

_DIRS = ["tests", "tests/a", "tests/a/deep", "tests/b"]
_FILES = st.sets(st.tuples(st.sampled_from(_DIRS), st.integers(0, 3)), min_size=1, max_size=6)


def _git(repo: Path, *args: str) -> str:
    config = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    argv = ["git", "-C", str(repo), *config, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def _collect(files, changed: str, conftest: str, cap: int | None, tree_fails: bool):
    """(names, the targets of each base run) for a commit editing ``changed`` and ``conftest``."""
    with tempfile.TemporaryDirectory() as made:
        repo = Path(made)
        for path in (*files, conftest):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("def test_x():\n    pass\n")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        task = SimpleNamespace(repo=repo, base_commit=base, test_roots=("tests",))
        runs: list[tuple[str, ...]] = []

        def run(_ctx, _commit, specs, *_a, **_k):
            runs.append(specs[0].targets)
            if tree_fails and len(runs) == 1:
                raise RuntimeError("the first run fails")
            return (SimpleNamespace(fixture_names=frozenset({"seen"})),)

        patches: list[Any] = [mock.patch.object(base_fixture_names, "run_verifiers", run)]
        if cap is not None:
            patches.append(
                mock.patch.object(base_fixture_names, "MAX_TREE_TARGETS", cap, create=True)
            )
        for patch in patches:
            patch.start()
        try:
            ctx = SimpleNamespace(account=None)
            names = base_fixture_names.collect(ctx, task, (changed, conftest), "run")
        finally:
            mock.patch.stopall()
        return names, runs


@given(_FILES, st.sampled_from(_DIRS), st.data())
@example({("tests/a", 0), ("tests/a", 1), ("tests/b", 0)}, "tests/a", None)  # the bug: sibling
def test_every_base_test_below_the_changed_conftest_is_collected(drawn, where, data):
    files = sorted(f"{d}/test_f{n}.py" for d, n in drawn)
    changed = files[0] if data is None else data.draw(st.sampled_from(files))
    names, runs = _collect(files, changed, f"{where}/conftest.py", None, False)
    below = {p for p in files if p.startswith(f"{where}/")}

    assert names == frozenset({"seen"}) and len(runs) == 1, runs
    assert set(runs[0]) == below | {changed}, f"{where}: {runs[0]}"


@given(_FILES, st.booleans())
@example({("tests", 0), ("tests", 1)}, True)
@example({("tests", 0), ("tests", 1)}, False)
def test_an_over_cap_or_failed_tree_run_still_collects_the_changed_file(drawn, over_cap):
    files = sorted(f"{d}/test_f{n}.py" for d, n in drawn)
    assume(len(files) > 1)
    cap = len(files) - 1 if over_cap else None
    names, runs = _collect(files, files[0], "tests/conftest.py", cap, not over_cap)

    assert names == frozenset({"seen"}), runs
    assert runs[-1] == (files[0],), runs
    assert len(runs) == (1 if over_cap else 2), runs
    if not over_cap:
        assert set(runs[0]) == set(files), runs

"""Shared helpers of the test_prop6_* files: a throwaway git repository per example."""

from __future__ import annotations

import contextlib
import os
import tempfile
from collections.abc import Iterator
from pathlib import Path

from conftest import commit_change, git
from hypothesis import HealthCheck, settings
from hypothesis import strategies as st

PROP = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "6")),
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.function_scoped_fixture],
)
# module names no interpreter or pytest ships
NAMES = st.from_regex(r"zq[a-z]{2,6}", fullmatch=True)


@contextlib.contextmanager
def scratch() -> Iterator[Path]:
    """A repository with one base commit (src/a.py), removed afterwards."""
    with tempfile.TemporaryDirectory(prefix="prop6-") as tmp:
        repo = Path(tmp).resolve() / "repo"
        repo.mkdir()
        git(repo, "init", "-q", "-b", "main", "--template=")
        git(repo, "config", "user.email", "test@example.invalid")
        git(repo, "config", "user.name", "test")
        commit_change(repo, {"src/a.py": "x = 1\n"})
        yield repo


def changed(repo: Path, base: str, commit: str) -> tuple[str, ...]:
    return tuple(git(repo, "diff", "--name-only", base, commit).split())

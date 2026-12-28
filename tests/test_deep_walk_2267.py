"""Python 3.11 walks by recursion: a tree too deep for it is reported and is no crash (#2267)."""

import os
import subprocess
import sys
import types
from pathlib import Path

import pytest

from cairnwork import mask_recheck, treecompare
from cairnwork.pycache_guard import forged_bytecode
from cairnwork.run_tree import discard_runs
from cairnwork.verifier_policy import cache_links, run_policy
from cairnwork_sandbox.backend import SandboxError


@pytest.fixture
def too_deep(monkeypatch):
    def walk(top, *args, **kwargs):
        yield os.fspath(top), [], []
        raise RecursionError

    def rglob(self, pattern):
        yield from ()
        raise RecursionError

    monkeypatch.setattr(os, "walk", walk)
    monkeypatch.setattr(Path, "rglob", rglob)


def test_the_scan_for_cache_links_fails_closed(tmp_path, too_deep):
    assert cache_links(tmp_path) == ("cache symlink scan failed: RecursionError",)


def test_bytecode_that_cannot_be_walked_is_a_finding(tmp_path, too_deep):
    (finding,) = forged_bytecode(tmp_path, tmp_path, ())
    assert finding.endswith("unreadable (directories nested too deep)")


def test_a_checkout_that_cannot_be_compared_is_different(tmp_path, monkeypatch, too_deep):
    monkeypatch.setattr(treecompare, "tree_entries", lambda repo, commit: {})
    differences = treecompare.tree_differences(tmp_path, "0" * 40, tmp_path)
    assert differences == ["unreadable (directories nested too deep)"]


def _policy(*args, **kwargs):
    list(Path("/").rglob("__pycache__"))


def test_a_policy_that_cannot_be_built_is_a_sandbox_error(tmp_path, too_deep):
    backend = types.SimpleNamespace(policy=_policy)
    work = tmp_path / "work" / "checkout"
    with pytest.raises(SandboxError, match="nested too deep"):
        run_policy(backend, sys.executable, tmp_path / "ini", tmp_path, work, tmp_path, None)


def test_a_policy_that_cannot_be_rebuilt_counts_as_a_change(monkeypatch, too_deep):
    monkeypatch.setattr(mask_recheck, "_home_names", lambda backend, policy: {})
    backend = types.SimpleNamespace(policy=_policy)
    policy, held = types.SimpleNamespace(inputs=()), types.SimpleNamespace(identity={})
    with pytest.raises(mask_recheck.MaskChanged, match="RecursionError"):
        mask_recheck._verify(backend, policy, held)  # type: ignore[arg-type]


def test_what_a_linked_private_directory_points_at_stays(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    (other / "log").write_text("keep")
    link = tmp_path / "private"
    link.symlink_to(other)
    after = tmp_path / "after"
    after.mkdir()
    discard_runs([types.SimpleNamespace(log_path=p / "log") for p in (link, after)])
    assert (other / "log").read_text() == "keep"
    assert not after.exists()


@pytest.fixture
def real_deep(tmp_path, monkeypatch):
    """1,100 real levels: more than the recursion limit, and on Linux less than the path limit."""
    monkeypatch.chdir(tmp_path)
    top = tmp_path / "t"
    os.mkdir(top)
    os.chdir(top)
    for _ in range(1100):
        os.mkdir("d")
        os.chdir("d")
    os.chdir(tmp_path)
    yield top
    subprocess.run(["rm", "-rf", str(top)], check=True)


def test_no_check_ends_on_a_real_deep_tree(real_deep, monkeypatch):
    monkeypatch.setattr(treecompare, "tree_entries", lambda repo, commit: {})
    cache_links(real_deep)
    forged_bytecode(real_deep, real_deep, ())
    assert treecompare.tree_differences(real_deep, "0" * 40, real_deep)


def test_a_private_directory_that_cannot_be_listed_does_not_stop_the_next(tmp_path, monkeypatch):
    closed, after = tmp_path / "closed", tmp_path / "after"
    for private in (closed, after):
        private.mkdir()
    listed = Path.iterdir

    def iterdir(self):
        if self == closed:
            raise PermissionError(13, "no")
        return listed(self)

    monkeypatch.setattr(Path, "iterdir", iterdir)
    discard_runs([types.SimpleNamespace(log_path=p / "log") for p in (closed, after)])
    assert not after.exists()

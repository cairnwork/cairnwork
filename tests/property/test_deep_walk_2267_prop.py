"""Property (#2267): wherever Python 3.11's recursive walk gives up, each check that walks a tree
answers with its own failure (never a ``RecursionError``, never a pass), and removing run
directories never reaches through a linked private directory.

The give-up is simulated, so it also runs on an iterative ``os.walk``: the walk hands out the first
``cut`` steps of the real tree and then raises. ``cut`` covers "before anything was seen" up to
"after everything was seen".
"""

from __future__ import annotations

import os
import shutil
import sys
import tempfile
import types
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

import inv_profiles  # noqa: F401 - loads the Hypothesis profile
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import mask_recheck, treecompare
from cairnwork.pycache_guard import forged_bytecode
from cairnwork.run_tags import DISCARD_MARK
from cairnwork.run_tree import discard_runs
from cairnwork.verifier_policy import cache_links, run_policy
from cairnwork_sandbox.backend import SandboxError
from cairnwork_sandbox.bwrap import cache_dirs

_dirs = st.lists(
    st.lists(st.sampled_from(["a", "b", "__pycache__"]), min_size=1, max_size=4), max_size=6
)
_files = st.lists(st.sampled_from(["m.py", "x.pyc", "t-pytest-9.pyc", "é"]), max_size=3)
_cut = st.integers(min_value=0, max_value=30)


@contextmanager
def _tree(dirs, files, link):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(os.path.realpath(tmp)) / "checkout"
        root.mkdir()
        made = [root]
        for parts in dirs:
            made.append(root.joinpath(*parts))
            made[-1].mkdir(parents=True, exist_ok=True)
        for i, name in enumerate(files):
            (made[-1 - i % len(made)] / name).write_text("x")
        if link:
            (made[-1] / "link").symlink_to(root.parent)
        yield root


def _walk_gives_up(root: Path, cut: int):
    steps = [(top, list(d), list(f)) for top, d, f in os.walk(root)]

    def walk(top, *args, **kwargs):
        assert os.fspath(top) == os.fspath(root)
        for here, dirs, files in steps[:cut]:
            yield here, list(dirs), list(files)
        raise RecursionError

    return mock.patch.object(os, "walk", walk)


def _rglob_gives_up(cut: int):
    real = Path.rglob

    def rglob(self, pattern):
        yield from list(real(self, pattern))[:cut]
        raise RecursionError

    return mock.patch.object(Path, "rglob", rglob)


@given(_dirs, _files, st.booleans(), _cut)
@example([], [], False, 0)
def test_the_cache_link_scan_fails_closed(dirs, files, link, cut):
    with _tree(dirs, files, link) as root, _walk_gives_up(root, cut):
        assert cache_links(root) == ("cache symlink scan failed: RecursionError",)


@given(_dirs, _files, st.booleans(), _cut)
@example([], [], False, 0)
def test_the_bytecode_scan_reports_what_it_could_not_walk(dirs, files, link, cut):
    with _tree(dirs, files, link) as root, _walk_gives_up(root, cut):
        findings = forged_bytecode(root, root, ())
        assert findings[-1].endswith("unreadable (directories nested too deep)"), findings


@given(_dirs, _files, st.booleans(), _cut)
@example([], [], False, 0)
def test_a_checkout_that_cannot_be_walked_is_different(dirs, files, link, cut):
    with (
        _tree(dirs, files, link) as root,
        _walk_gives_up(root, cut),
        mock.patch.object(treecompare, "tree_entries", lambda repo, commit: {}),
    ):
        differences = treecompare.tree_differences(root, "0" * 40, root)
        assert differences == ["unreadable (directories nested too deep)"]


@given(_dirs, _cut)
@example([], 0)
def test_a_policy_that_cannot_be_walked_is_a_sandbox_error(dirs, cut):
    backend = types.SimpleNamespace(policy=lambda **kw: cache_dirs(kw["no_cache_under"]))
    with _tree(dirs, [], False) as root, _rglob_gives_up(cut):
        private = root.parent / "private"
        with pytest.raises(Exception) as raised:
            run_policy(
                backend, sys.executable, private / "ini", private, root, root.parent / "run", None
            )
        assert isinstance(raised.value, SandboxError), repr(raised.value)


@given(_dirs, _cut)
@example([], 0)
def test_a_policy_that_cannot_be_walked_again_counts_as_a_change(dirs, cut):
    backend = types.SimpleNamespace(policy=lambda root, *_: cache_dirs((root,)))
    with _tree(dirs, [], False) as root, _rglob_gives_up(cut):
        policy = types.SimpleNamespace(inputs=(root, None, None), text="")
        held = types.SimpleNamespace(identity={})
        with pytest.raises(Exception) as raised:
            mask_recheck._verify(backend, policy, held)  # type: ignore[arg-type]
        assert isinstance(raised.value, mask_recheck.MaskChanged), repr(raised.value)


@given(st.lists(st.sampled_from(["plain", "deep", "linked"]), min_size=1, max_size=5))
@example(["linked"])
def test_discarding_runs_removes_every_real_one_and_nothing_behind_a_link(kinds):
    rmtree = shutil.rmtree

    def gives_up(path, *args, **kwargs):
        if any(Path(path).rglob("deep")):
            raise RecursionError
        rmtree(path, *args, **kwargs)

    with tempfile.TemporaryDirectory() as tmp:
        runs, privates = [], []
        for i, kind in enumerate(kinds):
            private = Path(tmp) / f"private{i}"
            real = Path(tmp) / f"elsewhere{i}" if kind == "linked" else private
            (real / "run").mkdir(parents=True)
            (real / "logs").mkdir()
            (real / "logs" / "hidden").write_text("x")
            (real / "log").write_text("x")
            if kind == "deep":
                (real / "run" / "deep").mkdir()
            if kind == "linked":
                private.symlink_to(real)
            runs.append(types.SimpleNamespace(log_path=private / "log"))
            privates.append((kind, private, real))
        with mock.patch.object(shutil, "rmtree", gives_up):
            discard_runs(runs)
        for kind, private, real in privates:
            if kind == "linked":
                assert (real / "log").exists() and (real / "logs" / "hidden").exists(), kinds
            elif kind == "deep":
                # the logs went first; the mark stays with run/ (#2273)
                assert {p.name for p in private.iterdir()} == {"run", DISCARD_MARK}, kinds
            else:
                assert not private.exists(), kinds

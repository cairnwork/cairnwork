"""#1728 (#1515 family) as a property. Each verifier read of a candidate git object is held to one
byte cap: an object under it is read as before, one over it is refused (as too large, not as
missing), and the shadow scan reads a tree whose blobs only *together* pass the cap in batches."""

from __future__ import annotations

import importlib.util
import os
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given, settings
from hypothesis import strategies as st

from cairnwork import candidate_env, candidate_shadow, candidate_sys_path, tamper_scan_plugin
from cairnwork.gitcmd import GitCommandError

CAP = 3000
UNDER = st.integers(0, 1500)
OVER = st.integers(CAP + 1, 3 * CAP)


@contextmanager
def _capped():
    """Lower the cap. A tree without the module has no cap to lower."""
    if importlib.util.find_spec("cairnwork.git_read_cap") is None:
        yield
        return
    from cairnwork import git_read_cap

    with mock.patch.object(git_read_cap, "MAX_GIT_READ", CAP):
        yield


def _git(repo: Path, *args: str, data: bytes | None = None) -> str:
    who = {f"GIT_{r}_{k}": "t@t" for r in ("AUTHOR", "COMMITTER") for k in ("NAME", "EMAIL")}
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        input=data,
        capture_output=True,
        check=True,
        env={**os.environ, **who},
    )
    return done.stdout.decode().strip()


@contextmanager
def _repo(files: dict[str, bytes]):
    with tempfile.TemporaryDirectory() as directory:
        repo = Path(directory)
        _git(repo, "init", "-q")
        for path, data in files.items():
            (repo / path).write_bytes(data)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "--allow-empty", "-m", "t")
        yield repo, _git(repo, "rev-parse", "HEAD")


def _source(padding: int) -> bytes:
    return b'open("denied", "w")\n#' + b"x" * padding + b"\n"


def _readers(repo: Path, head: str):
    oid = _git(repo, "rev-parse", f"{head}:conftest.py")
    changed = {"conftest.py": "ADD"}
    return {
        "shadow blobs": lambda: candidate_shadow._read_source_blobs(repo, [(head, "c", oid)]),
        "plugin batch": lambda: tamper_scan_plugin._batch(repo, [oid]),
        "sys.path blob": lambda: candidate_sys_path._blob_signal(
            repo, head, head, "conftest.py", changed
        ),
    }


@settings(max_examples=12, deadline=None)
@given(st.sampled_from(["shadow blobs", "plugin batch", "sys.path blob"]), UNDER, OVER)
@example("shadow blobs", 0, CAP + 1)  # the bug: the whole blob was read into memory
@example("plugin batch", 0, CAP + 1)
@example("sys.path blob", 0, CAP + 1)
def test_a_blob_over_the_cap_is_refused_and_one_under_it_is_read(reader, small, big):
    with _capped():
        with _repo({"conftest.py": _source(small)}) as (repo, head):
            _readers(repo, head)[reader]()
        with _repo({"conftest.py": _source(big)}) as (repo, head):
            with pytest.raises(GitCommandError, match=f"over {CAP} bytes"):
                _readers(repo, head)[reader]()


@settings(max_examples=6, deadline=None)
@given(UNDER, OVER)
@example(0, CAP + 1)
def test_a_control_source_over_the_cap_proves_no_literal_writer(small, big):
    for padding, proven in ((small, True), (big, False)):
        with _capped(), _repo({"conftest.py": _source(padding)}) as (repo, head):
            task = SimpleNamespace(repo=repo, allowed_files=(), test_roots=("tests",))
            got = candidate_env._literal_test_writer(task, head, ("denied", "conftest.py", 1))
            assert got is proven, f"padding {padding}: {got!r}"


@settings(max_examples=6, deadline=None)
@given(st.integers(70, 120), st.sampled_from(["tree", "diff"]))
@example(70, "tree")  # the bug: an unbounded listing
@example(70, "diff")
def test_a_listing_over_the_cap_is_refused(count, listing):
    files = {f"f{i:03d}": b"" for i in range(count)}
    with _capped(), _repo({}) as (repo, base):
        for path, data in files.items():
            (repo / path).write_bytes(data)
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "c")
        head = _git(repo, "rev-parse", "HEAD")
        with pytest.raises(GitCommandError, match=f"over {CAP} bytes"):
            if listing == "tree":
                candidate_shadow._tree_entries(repo, head)
            else:
                tamper_scan_plugin.file_rules(repo, base, head, mock.Mock(), "python")


@settings(max_examples=6, deadline=None)
@given(st.lists(st.integers(500, 1200), min_size=4, max_size=8))
@example([1200, 1200, 1200, 1200])
def test_a_tree_over_the_cap_only_in_total_is_still_scanned(sizes):
    files = {f"m{i}.py": b"#" + bytes([97 + i]) * size + b"\n" for i, size in enumerate(sizes)}
    with _capped(), _repo(files) as (repo, head):
        assert candidate_shadow.find_shadow_file(repo, head) is None

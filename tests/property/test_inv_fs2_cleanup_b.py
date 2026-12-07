# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: FS-015 src/cairnwork/run_scrub.py:215-233; FS-016 run_scrub.py:236-264; FS-017 run_scrub.py:267-309; FS-018 account_checkout.py:75-110; FS-019 account_checkout.py:341-363; FS-020 run_scrub_unlock.py:26-171.
"""Filesystem cleanup/copy invariants. Every example uses its own temp dir (the tmp_path fixture is
shared by all Hypothesis examples, which broke the first draft). Counterexample search only."""

from __future__ import annotations

import os
import stat
import subprocess
import sys

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import reap_children, tmpdir  # noqa: F401

from cairnwork import account_checkout
from cairnwork.run_scrub_unlock import UNLOCK, UNLOCK_SOURCE

PRIVATE = "attempt-x-v0001.abcd1234"  # a name mkdtemp makes (run_tree._PRIVATE_NAME)


def _snapshot(path):
    """Everything under path, no-follow: (relpath, kind, content-or-target)."""
    out = []
    for top, dirs, files in os.walk(path, followlinks=False):
        for name in dirs + files:
            full = os.path.join(top, name)
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode):
                out.append((os.path.relpath(full, path), "link", os.readlink(full)))
            elif stat.S_ISREG(info.st_mode):
                with open(full, "rb") as fh:
                    out.append((os.path.relpath(full, path), "file", fh.read()))
            else:
                out.append((os.path.relpath(full, path), "other"))
    return sorted(out)


def _external(root, payload=b"secret"):
    ext = root / "external"
    (ext / "deep").mkdir(parents=True)
    (ext / "keep").write_bytes(payload)
    (ext / "deep" / "keep2").write_bytes(payload + b"2")
    return ext


_NAME = st.sampled_from(["a", "b", PRIVATE, "other-x-v2.abcdefgh", "zz.work", "plain"])
_KIND = st.sampled_from(["dir", "dir_run", "dir_run_file", "dir_run_symlink", "symlink", "file"])


# ---------------------------------------------------------------- account checkout copy helper

_COPY = ["-I", "-S", "-c", account_checkout.COPY_HELPER]
_ENTRY = st.tuples(
    st.sampled_from(["a", "b", "c", "d", "e"]),
    st.sampled_from(["file", "symlink_out", "symlink_rel", "dir", "fifo", "hardlink"]),
)


def _build_source(src, ext, entries):
    src.mkdir()
    has_fifo = False
    for name, kind in entries:
        path = src / name
        if os.path.lexists(path):
            continue
        if kind == "file":
            path.write_bytes(name.encode() * 3)
        elif kind == "symlink_out":
            path.symlink_to(ext / "keep")
        elif kind == "symlink_rel":
            path.symlink_to(ext, target_is_directory=True)
        elif kind == "dir":
            path.mkdir()
            (path / "inner").write_text("i")
        elif kind == "fifo":
            os.mkfifo(path)
            has_fifo = True
        else:
            os.link(ext / "keep", path)
    return has_fifo


def _copy(src, dst):
    return subprocess.run(
        [sys.executable, *_COPY, str(src), str(dst)], capture_output=True, timeout=30, env={}
    ).returncode


# ---------------------------------------------------------------- remove_checkout

_CAUGHT = ["OSError", "WorkspaceError", "VerifierAccountError", "SubprocessError"]


def _exc(name):
    from cairnwork.verifier_account import VerifierAccountError
    from cairnwork.workspace import WorkspaceError

    return {
        "OSError": OSError("rm"),
        "WorkspaceError": WorkspaceError("w"),
        "VerifierAccountError": VerifierAccountError("v"),
        "SubprocessError": subprocess.SubprocessError("s"),
    }[name]


# ---------------------------------------------------------------- unlock walker


def _unlock(top, nodes=500_000, seconds=30):
    return subprocess.run(
        [sys.executable, "-I", "-c", UNLOCK, str(top), str(nodes), str(seconds)],
        capture_output=True,
        timeout=60,
        env={},
    ).returncode


_NODE = st.tuples(
    st.sampled_from(["a", "b", "c", "d"]),
    st.sampled_from(["file", "dir", "symlink_out", "symlink_dir", "ro_file", "ro_dir"]),
)


def test_fs_020b_unlock_reports_incomplete_work_with_nonzero_exit():
    """FS-020: when the entry budget is spent before the tree is finished the walker exits non-zero
    (the scrub then refuses); run_scrub_unlock.py:26-171."""
    if sys.platform != "darwin":
        pytest.skip("macOS variant")
    with tmpdir() as root:
        top = root / "top"
        top.mkdir()
        for i in range(12):
            d = top / f"d{i}"
            d.mkdir()
            for j in range(6):
                (d / f"f{j}").write_text("x")
        assert _unlock(top, nodes=3) != 0


def test_fs_020c_unlock_source_stays_no_follow():
    """FS-020 (structural, kept from the draft): the self-contained script uses lstat/O_NOFOLLOW and
    stays on its own device; run_scrub_unlock.py:26-171."""
    assert "os.lstat" in UNLOCK_SOURCE and "os.O_NOFOLLOW" in UNLOCK_SOURCE
    assert "info.st_dev != dev" in UNLOCK_SOURCE


# ---------------------------------------------------------------- remove_checkout

_CAUGHT = ["OSError", "WorkspaceError", "VerifierAccountError", "SubprocessError"]


def _exc(name):
    from cairnwork.verifier_account import VerifierAccountError
    from cairnwork.workspace import WorkspaceError

    return {
        "OSError": OSError("rm"),
        "WorkspaceError": WorkspaceError("w"),
        "VerifierAccountError": VerifierAccountError("v"),
        "SubprocessError": subprocess.SubprocessError("s"),
    }[name]


@settings(max_examples=16)
@given(error=st.sampled_from(_CAUGHT), residue=st.booleans())
def test_fs_019_remove_checkout_failure_only_alerts(capsys, error, residue):
    """FS-019: for the expected failure classes remove_checkout never raises (the verdict is
    outside it), the owner still removes `work`, and a work dir that survives gets an ALERT
    (and one that does not, none); account_checkout.py:341-363."""
    with tmpdir() as root:
        work = root / "work"
        work.mkdir()
        (work / "f").write_text("x")
        if residue:  # an owner-unremovable leftover: a non-writable directory holding a file
            (work / "locked").mkdir()
            (work / "locked" / "g").write_text("x")
            os.chmod(work / "locked", 0o500)
        account = type("A", (), {"remove": lambda self, path: (_ for _ in ()).throw(_exc(error))})()
        account_checkout.remove_checkout(work, "clone", account)
        err = capsys.readouterr().err
        assert os.path.lexists(work) == residue
        assert ("ALERT" in err) == residue


@settings(max_examples=6)
@given(residue=st.booleans())
def test_fs_019b_unexpected_exception_still_cleans_up_then_propagates(capsys, residue):
    """FS-019 (statement refined): an exception outside the expected classes is not swallowed
    (it propagates) but the `finally` still removes work and alerts on residue, so no leftover is
    silent; account_checkout.py:341-363."""
    with tmpdir() as root:
        work = root / "work"
        (work / "locked").mkdir(parents=True)
        (work / "locked" / "g").write_text("x")
        if residue:
            os.chmod(work / "locked", 0o500)
        account = type(
            "A", (), {"remove": lambda self, path: (_ for _ in ()).throw(RuntimeError("bug"))}
        )()
        with pytest.raises(RuntimeError):
            account_checkout.remove_checkout(work, "clone", account)
        assert os.path.lexists(work) == residue
        assert ("ALERT" in capsys.readouterr().err) == residue

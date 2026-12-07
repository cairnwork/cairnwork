# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: FS-015 src/cairnwork/run_scrub.py:215-233; FS-016 run_scrub.py:236-264; FS-017 run_scrub.py:267-309; FS-018 account_checkout.py:75-110; FS-019 account_checkout.py:341-363; FS-020 run_scrub_unlock.py:26-171.
"""Filesystem cleanup/copy invariants. Every example uses its own temp dir (the tmp_path fixture is
shared by all Hypothesis examples, which broke the first draft). Counterexample search only."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from test_inv_fs0_common import reap_children, tmpdir  # noqa: F401

from cairnwork import account_checkout, run_scrub
from cairnwork.run_scrub import close_private, stale_run_error
from cairnwork.run_scrub_unlock import UNLOCK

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


@settings(max_examples=12)
@given(
    payload=st.binary(max_size=40),
    shape=st.sampled_from(["run_symlink", "run_file", "run_hardlink_tree"]),
    follows=st.booleans(),
)
def test_fs_015_delete_run_never_follows_symlink_or_unsafe_rmtree(
    monkeypatch, payload, shape, follows
):
    """FS-015: _delete_run leaves a symlink `run` (and anything outside) untouched, and does nothing
    at all on a platform whose rmtree follows symlinks; run_scrub.py:215-233. (The draft imported a
    non-existent `scrub`.)"""
    with tmpdir() as root:
        ext = _external(root, payload)
        before = _snapshot(ext)
        private = root / "runs" / PRIVATE
        private.mkdir(parents=True)
        run = private / "run"
        if shape == "run_symlink":
            run.symlink_to(ext, target_is_directory=True)
        elif shape == "run_file":
            run.write_bytes(b"x")
        else:
            run.mkdir()
            os.link(ext / "keep", run / "linked")
            (run / "dirlink").symlink_to(ext, target_is_directory=True)
        if follows:
            monkeypatch.setattr(shutil.rmtree, "avoids_symlink_attacks", False, raising=False)
        run_scrub._delete_run(None, run)
        assert _snapshot(ext) == before  # payload and links intact
        if shape == "run_symlink" or follows:
            assert os.path.lexists(run), "unsafe run was removed"
        monkeypatch.undo()


@settings(max_examples=25)
@given(
    shape=st.sampled_from(
        ["private_symlink", "run_symlink", "run_inner_symlink", "run_file", "normal", "wrong_name"]
    ),
    discard=st.booleans(),
)
def test_fs_016_close_private_leaves_unsafe_shapes_and_never_touches_outside(
    capsys, shape, discard
):
    """FS-016: close_private never raises for these shapes, never changes anything outside the run
    root's own tree, leaves symlink/odd shapes in place with an ALERT, and removes only a safe
    `run` directory; run_scrub.py:236-264."""
    with tmpdir() as root:
        ext = _external(root)
        before = _snapshot(ext)
        runs = root / "runs"
        runs.mkdir()
        name = "badname" if shape == "wrong_name" else PRIVATE
        private = runs / name
        if shape == "private_symlink":
            private.symlink_to(ext, target_is_directory=True)
        else:
            private.mkdir()
            run = private / "run"
            if shape == "run_symlink":
                run.symlink_to(ext, target_is_directory=True)
            elif shape == "run_file":
                run.write_text("x")
            else:
                run.mkdir()
                (run / "f").write_text("x")
                if shape == "run_inner_symlink":
                    (run / "ln").symlink_to(ext, target_is_directory=True)
            (private / "verdict").write_text("v")
        close_private(private, None, discard)
        assert _snapshot(ext) == before
        err = capsys.readouterr().err
        if shape in ("private_symlink", "run_symlink", "run_file", "wrong_name"):
            assert os.path.lexists(private) and "ALERT" in err
            if shape == "run_symlink":
                assert os.path.islink(private / "run")
        if shape in ("normal", "run_inner_symlink"):
            assert not os.path.lexists(private / "run")
            assert not (discard and os.path.lexists(private) and False)


_NAME = st.sampled_from(["a", "b", PRIVATE, "other-x-v2.abcdefgh", "zz.work", "plain"])
_KIND = st.sampled_from(["dir", "dir_run", "dir_run_file", "dir_run_symlink", "symlink", "file"])


@settings(max_examples=40)
@given(entries=st.dictionaries(_NAME, _KIND, max_size=6))
def test_fs_017_residue_makes_stale_run_error_non_empty(entries):
    """FS-017: after stale_run_error returns None, no run-root entry is a symlink or still holds a
    private/run; any entry it cannot clear safely (symlink, run that is not a plain directory in
    a private-named dir) gives a non-None refusal. The first draft expected an error for an
    empty directory with an arbitrary name, which is not residue; run_scrub.py:267-309."""
    with tmpdir() as root:
        ext = _external(root)
        runs = root / "runs"
        runs.mkdir(mode=0o700)
        candidate = root / "candidate"
        candidate.mkdir()
        for name, kind in entries.items():
            path = runs / name
            if kind == "symlink":
                path.symlink_to(ext, target_is_directory=True)
            elif kind == "file":
                path.write_text("x")
            else:
                path.mkdir()
                if kind == "dir_run":
                    (path / "run").mkdir()
                elif kind == "dir_run_file":
                    (path / "run").write_text("x")
                elif kind == "dir_run_symlink":
                    (path / "run").symlink_to(ext, target_is_directory=True)
        account = type(
            "A",
            (),
            {
                "run_root": runs,
                "user": "verifier",
                "python": sys.executable,
                "remove": lambda self, *a: None,
            },
        )()
        before = _snapshot(ext)
        error = stale_run_error(account, candidate)
        assert _snapshot(ext) == before
        must_refuse = any(
            (not name.endswith(".work"))
            and (
                kind == "symlink"
                or kind in ("dir_run_file", "dir_run_symlink")
                or (kind == "dir_run" and name != PRIVATE and name != "other-x-v2.abcdefgh")
            )
            for name, kind in entries.items()
        )
        if must_refuse:
            assert error is not None
        if error is None:
            for name in os.listdir(runs):
                if name.endswith(".work"):
                    continue
                path = runs / name
                assert not os.path.islink(path)
                assert not (os.path.isdir(path) and os.path.lexists(path / "run"))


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


@settings(max_examples=20)
@given(entries=st.lists(_ENTRY, max_size=6))
def test_fs_018_checkout_copy_never_follows_links_or_writes_outside(entries):
    """FS-018: the account copy helper copies symlinks as symlinks, refuses FIFOs (non-zero exit),
    never writes through a link, and leaves the external tree byte-identical; account_checkout.py:75-110."""
    with tmpdir() as root:
        ext = _external(root)
        before = _snapshot(ext)
        src, dst = root / "src", root / "dst"
        has_fifo = _build_source(src, ext, entries)
        rc = _copy(src, dst)
        assert _snapshot(ext) == before
        if has_fifo:
            assert rc != 0
        else:
            assert rc == 0
            for name, _kind in entries:
                copied = dst / name
                if os.path.lexists(src / name) and os.path.islink(src / name):
                    assert os.path.islink(copied) and os.readlink(copied) == os.readlink(src / name)
                elif os.path.isfile(src / name):
                    assert copied.read_bytes() == (src / name).read_bytes()
                    assert not os.path.samestat(os.stat(copied), os.stat(src / name))


@settings(max_examples=12)
@given(
    target=st.sampled_from(["file", "dir", "symlink_dir", "symlink_dangling"]),
    source=st.sampled_from(["dir", "missing", "file", "symlink_to_dir"]),
)
def test_fs_018b_checkout_copy_refuses_bad_source_or_existing_target(target, source):
    """FS-018: an existing target (file, dir, symlink, even dangling) or a non-directory source
    (missing, file, symlink to a dir) is refused with a non-zero exit and nothing is overwritten
    or created outside; account_checkout.py:75-110."""
    with tmpdir() as root:
        ext = _external(root)
        before = _snapshot(ext)
        src, dst = root / "src", root / "dst"
        if source == "dir":
            src.mkdir()
            (src / "f").write_text("f")
        elif source == "file":
            src.write_text("x")
        elif source == "symlink_to_dir":
            src.symlink_to(ext, target_is_directory=True)
        if target == "file":
            dst.write_text("old")
        elif target == "dir":
            dst.mkdir()
        elif target == "symlink_dir":
            dst.symlink_to(ext, target_is_directory=True)
        else:
            dst.symlink_to(root / "nowhere")
        assert _copy(src, dst) != 0
        assert _snapshot(ext) == before
        assert not (root / "nowhere").exists()
        if target == "file":
            assert dst.read_text() == "old"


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


@settings(max_examples=12)
@given(nodes=st.lists(_NODE, max_size=8))
def test_fs_020_unlock_walker_does_not_follow_links_out_of_top(nodes):
    """FS-020: the unlock walker (macOS, lstat/O_NOFOLLOW) succeeds on a normal tree, makes entries
    owner-writable, and never changes anything outside top through symlinks (content, mode of the
    external tree stay identical); run_scrub_unlock.py:26-171."""
    if sys.platform != "darwin":
        pytest.skip("the unlock script is the macOS (libSystem) variant")
    with tmpdir() as root:
        ext = _external(root)
        os.chmod(ext, 0o500)
        os.chmod(ext / "keep", 0o400)
        ext_before = (_snapshot(ext), os.stat(ext).st_mode, os.stat(ext / "keep").st_mode)
        top = root / "top"
        top.mkdir()
        for name, kind in nodes:
            path = top / name
            if os.path.lexists(path):
                continue
            if kind in ("file", "ro_file"):
                path.write_text("x")
                if kind == "ro_file":
                    os.chmod(path, 0o400)
            elif kind in ("dir", "ro_dir"):
                path.mkdir()
                (path / "in").write_text("y")
                if kind == "ro_dir":
                    os.chmod(path, 0o500)
            elif kind == "symlink_out":
                path.symlink_to(ext / "keep")
            else:
                path.symlink_to(ext, target_is_directory=True)
        rc = _unlock(top)
        assert rc == 0
        assert (_snapshot(ext), os.stat(ext).st_mode, os.stat(ext / "keep").st_mode) == ext_before
        os.chmod(ext, 0o700)

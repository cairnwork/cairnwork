# ruff: noqa: E501  (test-only long lines; split from test_inv2_fs_unlock.py)
"""Shared helpers for the inv2-fs FS-020 unlock tests (split from test_inv2_fs_unlock.py)."""

from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

from cairnwork.run_scrub_unlock import UNLOCK_SOURCE

PROVE = os.environ.get("INV2_PROVE") == "1"


def _meta(path):
    i = os.lstat(path)
    return (i.st_mode, i.st_flags, i.st_mtime_ns, i.st_ctime_ns, i.st_uid, i.st_size)  # pyright: ignore[reportAttributeAccessIssue]


def snapshot_all(root):
    """No-follow snapshot incl. metadata (ctime catches any touch, even a no-op chmod)."""
    out = {}
    for d, dirs, files in os.walk(root, followlinks=False):
        for n in [""] + dirs + files:
            p = os.path.join(d, n) if n else d
            m = _meta(p)
            if stat.S_ISLNK(m[0]):
                out[p] = (m, os.readlink(p))
            elif stat.S_ISREG(m[0]):
                out[p] = (m, Path(p).read_bytes())
            else:
                out[p] = (m, None)
    return out


def run_unlock(top, nodes=500_000, seconds=30, source=UNLOCK_SOURCE):
    return subprocess.run(
        [sys.executable, "-I", "-c", source, str(top), str(nodes), str(seconds)],
        capture_output=True,
        timeout=120,
        env={},
    )


def make_ext(base):
    ext = Path(base) / "ext"
    (ext / "deep").mkdir(parents=True)
    (ext / "keep").write_bytes(b"secret")
    (ext / "deep" / "k2").write_bytes(b"s2")
    os.chflags(ext / "keep", stat.UF_IMMUTABLE)  # a follow would clear this flag  # pyright: ignore[reportAttributeAccessIssue]
    os.chmod(ext / "deep", 0o500)
    os.chmod(ext, 0o500)
    return ext


def free_ext(ext):
    os.chmod(ext, 0o700)
    os.chmod(ext / "deep", 0o700)
    os.chflags(ext / "keep", 0)  # pyright: ignore[reportAttributeAccessIssue]

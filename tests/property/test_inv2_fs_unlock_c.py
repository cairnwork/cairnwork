# ruff: noqa: E501  (test-only long lines; split from test_inv2_fs_unlock.py)
"""inv2-fs FS-020 part C: exhaustive small trees (split from test_inv2_fs_unlock.py)."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest
from _inv2_fs_common import PROVE

from cairnwork.run_scrub_unlock import UNLOCK_SOURCE

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS libSystem walker")
# ---------------------------------------------------------------- C: exhaustive trees
BATCH = r"""
import json, os, shutil, stat, sys, itertools
from pathlib import Path
levels, base, srcf, outp = int(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
slice_ = len(sys.argv) > 5 and sys.argv[5] == "slice"  # top = (dir with full levels-1 content, simple slot)
src = open(srcf).read()
def D(k):
    if k == 0:
        yield (); return
    opts = [None, "file", "lin", "lout", "lself"] + [("dir", c) for c in D(k - 1)]
    for i in range(len(opts)):
        for j in range(i, len(opts)):
            yield (opts[i], opts[j])
def build(path, content, top, ext):
    for i, e in enumerate(content):
        if e is None: continue
        p = os.path.join(path, "ab"[i])
        if e == "file": Path(p).write_text("x")
        elif e == "lin": os.symlink(top, p)
        elif e == "lout": os.symlink(ext if i == 0 else os.path.join(ext, "keep"), p)
        elif e == "lself": os.symlink(p, p)
        else:
            os.mkdir(p); build(p, e[1], top, ext)
def meta(p):
    i = os.lstat(p); return [i.st_mode, i.st_flags, i.st_mtime_ns, i.st_ctime_ns, i.st_uid, i.st_size]
def snap(root, content=False):
    out = {}
    for d, dirs, files in os.walk(root, followlinks=False):
        for n in [""] + dirs + files:
            p = os.path.join(d, n) if n else d
            m = meta(p)
            if not content:
                out[p] = m
            else:
                st = m[0]
                out[os.path.relpath(p, root)] = ("l", os.readlink(p)) if stat.S_ISLNK(st) else \
                    ("f", Path(p).read_bytes()) if stat.S_ISREG(st) else ("d",)
    return out
ext = os.path.join(base, "ext")
os.makedirs(os.path.join(ext, "deep"))
Path(ext, "keep").write_bytes(b"secret"); Path(ext, "deep", "k2").write_bytes(b"s2")
os.chflags(os.path.join(ext, "keep"), stat.UF_IMMUTABLE)
os.chmod(os.path.join(ext, "deep"), 0o500); os.chmod(ext, 0o500)
ext_before = snap(ext)
n = bad = 0; examples = []
def contents():
    if not slice_:
        yield from D(levels); return
    for sub in D(levels - 1):
        for other in [None, "file", "lin", "lout", "lself"]:
            yield (("dir", sub), other)
for content in contents():
    top = os.path.join(base, "top"); os.mkdir(top)
    build(top, content, top, ext)
    tree_before = snap(top, content=True)
    pid = os.fork()
    if pid == 0:
        sys.argv = ["x", top, "500000", "30"]
        rc = 0
        try:
            exec(src, {"__name__": "__main__"})
        except SystemExit as e:
            rc = 0 if e.code is None else (e.code if isinstance(e.code, int) else 1)
        except BaseException:
            rc = 99
        os._exit(rc)
    _, status = os.waitpid(pid, 0)
    rc = os.waitstatus_to_exitcode(status)
    n += 1
    problems = []
    if rc != 0: problems.append(f"rc={rc}")
    if snap(ext) != ext_before: problems.append("outside-changed")
    if snap(top, content=True) != tree_before: problems.append("tree-content-changed")
    if problems:
        bad += 1
        if len(examples) < 5: examples.append([repr(content), problems])
    # cleanup
    for d, dirs, files in os.walk(top):
        os.chmod(d, 0o700)
    shutil.rmtree(top)
os.chmod(ext, 0o700); os.chmod(os.path.join(ext, "deep"), 0o700); os.chflags(os.path.join(ext, "keep"), 0)
shutil.rmtree(ext)
json.dump({"trees": n, "bad": bad, "examples": examples}, open(outp, "w"))
"""


def _count(levels):
    d = 1
    for _ in range(levels):
        o = 5 + d
        d = o * (o + 1) // 2
    return d


def _count_slice(levels):
    return _count(levels - 1) * 5


@pytest.mark.parametrize(
    "levels,mode",
    [(1, ""), (2, "")]
    + ([(3, "slice")] if PROVE else [])
    + ([(3, "")] if os.environ.get("INV2_FULL3") == "1" else []),
)
def test_fs020_exhaustive_small_trees(tmp_path, levels, mode):
    """C: every tree (unordered pair of slots per directory; slot in {none,file,symlink->top (a
    cycle),symlink->outside (dir or file),symlink->itself,dir}; depth<=levels) -> rc==0, outside
    (content/mode/flags/mtime/ctime) unchanged, tree content unchanged."""
    batch = tmp_path / "batch.py"
    batch.write_text(BATCH)
    srcf = tmp_path / "src.py"
    srcf.write_text(UNLOCK_SOURCE)
    base = tmp_path / "work"
    base.mkdir()
    outp = tmp_path / "out.json"
    subprocess.run(
        [sys.executable, "-I", str(batch), str(levels), str(base), str(srcf), str(outp), mode],
        check=True,
        timeout=14400 if PROVE else 300,
    )
    res = json.loads(outp.read_text())
    assert res["trees"] == (_count_slice(levels) if mode else _count(levels))
    assert res["bad"] == 0, res["examples"]
    if PROVE:
        shutil.copy(
            outp, os.environ.get("INV2_OUT", "/tmp") + f"/fs_exhaustive_{levels}{mode}.json"
        )

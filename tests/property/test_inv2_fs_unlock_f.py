# ruff: noqa: E501  (test-only long lines; split from test_inv2_fs_unlock.py)
"""inv2-fs FS-020 part F: TOCTOU stress, NO_CEX only (split)."""

from __future__ import annotations

import subprocess
import sys

import pytest
from _inv2_fs_common import free_ext, make_ext, run_unlock, snapshot_all

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS libSystem walker")


# ---------------------------------------------------------------- F: TOCTOU stress (NO_CEX only)
def test_fs020_swap_race_stress_never_touches_outside(tmp_path):
    """F: an attacker process swaps a directory for a symlink->outside (and back) while the walker
    runs. Not exhaustive (NO_CEX_FOUND level evidence)."""
    ext = make_ext(tmp_path)
    before = snapshot_all(ext)
    top = tmp_path / "top"
    top.mkdir()
    for i in range(30):
        d = top / f"d{i}"
        d.mkdir()
        for j in range(30):
            (d / f"f{j}").write_text("x")
    swap = tmp_path / "swap.py"
    swap.write_text(
        "import os,sys,time\ntop,ext=sys.argv[1:3]\nend=time.time()+float(sys.argv[3])\n"
        "i=0\nwhile time.time()<end:\n"
        "  p=os.path.join(top,'d%d'%(i%30)); q=p+'.x'\n"
        "  try:\n    os.rename(p,q); os.symlink(ext,p); os.unlink(p); os.rename(q,p)\n"
        "  except OSError: pass\n  i+=1\n"
    )
    att = subprocess.Popen(
        [sys.executable, "-I", str(swap), str(top), str(ext), "6"], start_new_session=True
    )
    try:
        for _ in range(3):
            run_unlock(top, nodes=100_000, seconds=10)
    finally:
        att.wait(30)
    assert snapshot_all(ext) == before
    free_ext(ext)


def repro_fs020_dev():
    """Manual repro: hdiutil create -size 5m -fs HFS+ x.dmg; mkdir -p top/mnt;
    hdiutil attach -nobrowse -mountpoint top/mnt x.dmg; chflags uchg top/mnt;
    python3 -I -c "$UNLOCK" top 500000 30  -> rc 1, but `ls -lOd top/mnt` shows uchg cleared."""

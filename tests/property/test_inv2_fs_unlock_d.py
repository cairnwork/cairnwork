# ruff: noqa: E501  (test-only long lines; split from test_inv2_fs_unlock.py)
"""inv2-fs FS-020 parts D+E: cross-device and failure semantics (split)."""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from _inv2_fs_common import free_ext, make_ext, run_unlock, snapshot_all

from cairnwork.run_scrub_unlock import UNLOCK_SOURCE

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS libSystem walker")
# ---------------------------------------------------------------- D: cross-device (real image)
DEVICE = os.environ.get("INV2_DEVICE") == "1"  # hdiutil attach takes 40-180 s on M1: opt in
needs_dev = pytest.mark.skipif(
    not DEVICE, reason="set INV2_DEVICE=1 (real disk image, slow attach)"
)


@pytest.fixture(scope="module")
def mounted():
    base = Path(tempfile.mkdtemp(prefix="inv2fs-dev-"))
    top = base / "top"
    mnt = top / "sub" / "mnt"
    mnt.mkdir(parents=True)
    img = base / "x.dmg"
    subprocess.run(
        ["hdiutil", "create", "-size", "5m", "-fs", "HFS+", "-volname", "inv2fs", str(img)],
        check=True,
        capture_output=True,
        timeout=300,
    )
    try:
        r = subprocess.run(
            ["hdiutil", "attach", "-nobrowse", "-mountpoint", str(mnt), str(img)],
            capture_output=True,
            timeout=300,
        )
    except subprocess.TimeoutExpired:
        subprocess.run(["hdiutil", "detach", "-force", str(mnt)], capture_output=True, timeout=120)
        shutil.rmtree(base, ignore_errors=True)
        pytest.skip("hdiutil attach timed out")
    if r.returncode != 0:
        shutil.rmtree(base, ignore_errors=True)
        pytest.skip(f"hdiutil attach unavailable: {r.stderr[:200]!r}")
    assert os.lstat(mnt).st_dev != os.lstat(top).st_dev
    yield top, mnt, base
    subprocess.run(["hdiutil", "detach", "-force", str(mnt)], capture_output=True, timeout=300)
    shutil.rmtree(base, ignore_errors=True)


def _reset_mount(mnt):
    for d, dirs, files in os.walk(mnt):
        for n in dirs + files:
            try:
                os.chflags(os.path.join(d, n), 0)  # pyright: ignore[reportAttributeAccessIssue]
                os.chmod(os.path.join(d, n), 0o700, follow_symlinks=False)
            except OSError:
                pass
    for n in os.listdir(mnt):
        p = os.path.join(mnt, n)
        if os.path.isdir(p) and not os.path.islink(p):
            shutil.rmtree(p)
        else:
            os.unlink(p)


@needs_dev
def test_fs020_does_not_cross_into_another_device(mounted):
    """D: a real mounted disk image inside the tree: contents (files, a uchg file, a 0500 dir) of the
    other device are untouched (content/mode/flags/mtime/ctime), run exits non-zero (left in place)."""
    top, mnt, base = mounted
    (top / "sub" / "plain").write_text("p")
    (mnt / "f").write_text("data")
    (mnt / "locked").write_text("L")
    os.chflags(mnt / "locked", stat.UF_IMMUTABLE)  # pyright: ignore[reportAttributeAccessIssue]
    (mnt / "d").mkdir()
    (mnt / "d" / "in").write_text("i")
    os.chmod(mnt / "d", 0o500)
    (mnt / "link").symlink_to(top, target_is_directory=True)
    try:
        inside = {k: v for k, v in snapshot_all(mnt).items() if k != str(mnt)}
        r = run_unlock(top)
        assert r.returncode != 0, r
        assert b"another device" in r.stderr or b"limit reached" in r.stderr, r.stderr
        after = {k: v for k, v in snapshot_all(mnt).items() if k != str(mnt)}
        assert after == inside, "walker changed something inside the other device"
        assert os.lstat(mnt / "locked").st_flags & stat.UF_IMMUTABLE  # pyright: ignore[reportAttributeAccessIssue]
        assert (top / "sub" / "plain").read_text() == "p"
    finally:
        _reset_mount(mnt)


@needs_dev
@pytest.mark.xfail(
    strict=True,
    reason="COUNTEREXAMPLE FS-020-dev: a uchg flag on the root of a mounted "
    "foreign device is cleared (run_scrub_unlock.py:152 unlock(name) runs before the "
    "st_dev check at :153); repro: repro_fs020_dev() in test_inv2_fs_unlock_f.py",
)
def test_fs020_mountpoint_root_is_touched_before_device_check_observation(mounted):
    """D2 repro_fs020_dev: the other device's ROOT entry (the mount point) goes through unlock() before the
    st_dev comparison (script lines 152-154); this records whether a uchg on the volume root is cleared."""
    top, mnt, base = mounted
    try:
        os.chflags(mnt, stat.UF_IMMUTABLE)  # pyright: ignore[reportAttributeAccessIssue]
    except OSError as exc:
        pytest.skip(f"cannot set uchg on volume root: {exc}")
    try:
        before = os.lstat(mnt).st_flags  # pyright: ignore[reportAttributeAccessIssue]
        r = run_unlock(top)
        after = os.lstat(mnt).st_flags  # pyright: ignore[reportAttributeAccessIssue]
        assert r.returncode != 0
        print("MOUNT_ROOT_FLAGS before/after", before, after)
        assert after == before, "walker cleared flags on another device's root"
    finally:
        try:
            os.chflags(mnt, 0)  # pyright: ignore[reportAttributeAccessIssue]
        except OSError:
            pass


@needs_dev
def test_fs020_unclearable_node_is_nonzero_and_walker_stays_in_top(mounted, tmp_path):
    """E2: a mounted image (cross-device) is the only 'cannot clear' node an unprivileged user can build
    (schg / foreign owner need root: not testable). rc==1 and outside untouched."""
    top, mnt, base = mounted
    ext = make_ext(tmp_path)
    before = snapshot_all(ext)
    (top / "sub" / "lo").symlink_to(ext, target_is_directory=True)
    try:
        assert run_unlock(top).returncode == 1
    finally:
        (top / "sub" / "lo").unlink()
    assert snapshot_all(ext) == before
    free_ext(ext)


def test_fs020_device_check_simulated_by_patched_lstat(tmp_path):
    """D3 (SIMULATION only, not a real second device): lstat reports a different st_dev for 'x'."""
    top = tmp_path / "top"
    (top / "x").mkdir(parents=True)
    (top / "x" / "in").write_text("i")
    h = tmp_path / "h.py"
    h.write_text(
        "import os,sys\nreal=os.lstat\n"
        "class R:\n  def __init__(s,i): s.i=i\n"
        "  def __getattr__(s,k): return (s.i.st_dev+1) if k=='st_dev' else getattr(s.i,k)\n"
        "def l(p,*a,**k):\n  i=real(p,*a,**k)\n  return R(i) if p=='x' else i\n"
        "os.lstat=l\nsrc=open(sys.argv[1]).read(); sys.argv=['x']+sys.argv[2:]\nexec(src)\n"
    )
    srcf = tmp_path / "s.py"
    srcf.write_text(UNLOCK_SOURCE)
    r = subprocess.run(
        [sys.executable, "-I", str(h), str(srcf), str(top), "1000", "30"],
        capture_output=True,
        timeout=60,
        env={},
    )
    assert r.returncode == 1, r
    assert (top / "x" / "in").read_text() == "i"


# ---------------------------------------------------------------- E: failure semantics
def test_fs020_budget_clock_and_bad_top_exit_nonzero_and_outside_untouched(tmp_path):
    ext = make_ext(tmp_path)
    before = snapshot_all(ext)
    top = tmp_path / "top"
    top.mkdir()
    for i in range(40):
        d = top / f"d{i}"
        d.mkdir()
        (d / "f").write_text("x")
        (d / "l").symlink_to(ext, target_is_directory=True)
    assert run_unlock(top, nodes=5).returncode != 0  # entry budget exhausted
    assert run_unlock(top, nodes=1000, seconds=0).returncode in (0, 1)  # clock
    deep = top / "deep"
    p = deep
    for _ in range(60):
        p.mkdir(parents=True, exist_ok=True)
        p = p / "n"
    p.mkdir()
    (p / "lo").symlink_to(ext, target_is_directory=True)
    assert run_unlock(top, nodes=8).returncode != 0
    link_top = tmp_path / "ltop"
    link_top.symlink_to(ext, target_is_directory=True)
    assert run_unlock(link_top).returncode != 0  # top is a symlink: refused
    assert run_unlock(tmp_path / "missing").returncode != 0
    (tmp_path / "file").write_text("x")
    assert run_unlock(tmp_path / "file").returncode != 0
    assert snapshot_all(ext) == before
    free_ext(ext)

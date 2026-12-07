"""inv2-fs: FS-020 hardening, the unlock walker (run_scrub_unlock.py:26-171).

macOS only (libSystem setattrlist/lchflags). Run on a Darwin host:
  default            : exhaustive trees with 2 levels (351 contents) + device/budget/call tests
  INV2_PROVE=1       : level-3 slice (1,755 trees: one slot holds a full level-2 dir, other slot simple)
  INV2_FULL3=1       : full level 3 (63,546 contents) -- about 2 h
Claims (all bounded, see results/fs.md):
  A  static: the walker's source names only a whitelisted set of path-taking os calls.
  B  dynamic call log: every call on a path is no-follow (O_NOFOLLOW, follow_symlinks=False,
     lchflags, setattrlist option 1) and names are single components relative to cwd.
  C  exhaustive small trees: outside tree unchanged (content, mode, flags, mtime, ctime) and rc==0.
  D  cross-device (real hdiutil image): contents of the other device untouched, rc != 0.
  E  budgets / bad top: rc != 0 and outside unchanged.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from cairnwork.run_scrub_unlock import UNLOCK_SOURCE

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS libSystem walker")
PROVE = os.environ.get("INV2_PROVE") == "1"


def _meta(path):
    i = os.lstat(path)
    return (i.st_mode, i.st_flags, i.st_mtime_ns, i.st_ctime_ns, i.st_uid, i.st_size)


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
        capture_output=True, timeout=120, env={},
    )


def make_ext(base):
    ext = Path(base) / "ext"
    (ext / "deep").mkdir(parents=True)
    (ext / "keep").write_bytes(b"secret")
    (ext / "deep" / "k2").write_bytes(b"s2")
    os.chflags(ext / "keep", stat.UF_IMMUTABLE)  # a follow would clear this flag
    os.chmod(ext / "deep", 0o500)
    os.chmod(ext, 0o500)
    return ext


def free_ext(ext):
    os.chmod(ext, 0o700)
    os.chmod(ext / "deep", 0o700)
    os.chflags(ext / "keep", 0)


# ---------------------------------------------------------------- A: static whitelist
OS_PATH_CALLS_ALLOWED = {  # os.<name> used by the walker, each audited below
    "lstat", "lchflags", "rename", "chmod", "access", "open", "fstat", "scandir",
    "fchdir", "chdir", "fsencode", "urandom", "path", "O_RDONLY", "O_DIRECTORY", "O_NOFOLLOW",
    "close", "W_OK", "X_OK",
}


def test_fs020_static_only_whitelisted_os_attributes():
    """A: the closed set of os.* attributes in the walker; no os.stat/chflags/chown/utime/walk/
    listdir/path.realpath/open-by-name-without-NOFOLLOW exists in the source."""
    tree = ast.parse(UNLOCK_SOURCE)
    used = {n.attr for n in ast.walk(tree)
            if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os"}
    assert used <= OS_PATH_CALLS_ALLOWED, used - OS_PATH_CALLS_ALLOWED
    # os.path.* is used only for join
    pathattrs = {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)
                 and isinstance(n.value, ast.Attribute) and n.value.attr == "path"}
    assert pathattrs == {"join"}
    # every os.open/chmod/access/scandir call: flags / follow_symlinks keyword audited
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) \
                and isinstance(n.func.value, ast.Name) and n.func.value.id == "os":
            f = n.func.attr
            kws = {k.arg: ast.unparse(k.value) for k in n.keywords}
            if f in ("chmod", "access"):
                assert kws.get("follow_symlinks") == "False", ast.unparse(n)
            if f == "open":
                assert ast.unparse(n.args[1]) == "DIR", ast.unparse(n)
    # the attempt()-wrapped calls pass os.chmod/os.lchflags/os.rename (not stat/chflags)
    assert "DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW" in UNLOCK_SOURCE


# ---------------------------------------------------------------- B: dynamic call log
LOGGER = r'''
import ctypes, json, os, sys
LOG = []
def wrap(mod, name):
    real = getattr(mod, name)
    def w(*a, **k):
        LOG.append((name, [x if isinstance(x, (str, bytes, int, float, bool, type(None))) else repr(x) for x in a],
                    {kk: (vv if isinstance(vv, (str, int, bool, type(None))) else repr(vv)) for kk, vv in k.items()}))
        return real(*a, **k)
    setattr(mod, name, w)
for n in ("lstat", "stat", "lchflags", "chflags", "rename", "chmod", "access", "open", "fstat",
          "scandir", "fchdir", "chdir", "listdir", "unlink", "rmdir", "chown", "lchown", "utime",
          "symlink", "link", "mkdir", "readlink", "remove", "truncate"):
    wrap(os, n)
realcdll = ctypes.CDLL
class Fn:
    def __init__(self, f): self.__dict__["f"] = f
    def __setattr__(self, k, v): setattr(self.f, k, v)
    def __call__(self, *a):
        LOG.append(("setattrlist", [a[0].decode(), a[3], a[4]], {}))
        return self.f(*a)
class Lib:
    def __init__(self, l): self.l = l
    def __getattr__(self, k):
        f = getattr(self.l, k)
        return Fn(f) if k == "setattrlist" else f
ctypes.CDLL = lambda *a, **k: Lib(realcdll(*a, **k))
src = open(sys.argv[1]).read(); logp = sys.argv[2]; sys.argv = ["x"] + sys.argv[3:]
rc = 0
try:
    exec(src, {"__name__": "__main__"})
except SystemExit as e:
    rc = 0 if e.code is None else (e.code if isinstance(e.code, int) else 1)
json.dump({"rc": rc, "log": LOG}, open(logp, "w"))
'''


def _link_kinds(ext, top):
    (top / "f").write_text("x")
    (top / "d").mkdir()
    (top / "d" / "g").write_text("y")
    (top / "lo").symlink_to(ext, target_is_directory=True)
    (top / "lf").symlink_to(ext / "keep")
    (top / "lt").symlink_to(top, target_is_directory=True)
    (top / "ls").symlink_to(top / "ls")
    (top / "d" / "lo2").symlink_to(ext, target_is_directory=True)


def test_fs020_dynamic_every_path_call_is_nofollow(tmp_path):
    """B: logged os/ctypes calls on a tree holding all link kinds: only no-follow forms,
    names are single components relative to cwd (top itself excepted), nothing forbidden is called."""
    ext = make_ext(tmp_path)
    top = tmp_path / "top"
    top.mkdir()
    _link_kinds(ext, top)
    before = snapshot_all(ext)
    harness = tmp_path / "h.py"
    harness.write_text(LOGGER)
    srcf = tmp_path / "src.py"
    srcf.write_text(UNLOCK_SOURCE)
    logp = tmp_path / "log.json"
    subprocess.run([sys.executable, "-I", str(harness), str(srcf), str(logp), str(top), "500000", "30"],
                   check=True, capture_output=True, timeout=120, env={})
    data = json.loads(logp.read_text())
    assert data["rc"] == 0
    log = data["log"]
    names = {c[0] for c in log}
    forbidden = {"stat", "chflags", "listdir", "unlink", "rmdir", "chown", "lchown", "utime",
                 "symlink", "link", "mkdir", "readlink", "remove", "truncate"}
    assert not (names & forbidden), names & forbidden
    flags_ok = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    for name, a, k in log:
        if name == "open":
            assert a[1] == flags_ok and "dir_fd" not in k, (name, a, k)
        elif name in ("chmod", "access"):
            assert k.get("follow_symlinks") is False, (name, a, k)
        elif name == "scandir":
            assert isinstance(a[0], int), (name, a)  # by fd, never by path
        elif name == "setattrlist":
            assert a[2] == 1, (name, a)  # FSOPT_NOFOLLOW
        elif name == "rename":
            assert "/" not in a[0] and a[1].startswith(str(top) + "/.unlock-"), (name, a)
        if name in ("lstat", "lchflags", "chmod", "access", "open", "setattrlist"):
            p = a[0] if isinstance(a[0], str) else None
            if p is not None and p != str(top):
                assert "/" not in p, (name, p)
    assert {"open", "lstat", "setattrlist", "fchdir", "scandir"} <= names
    assert snapshot_all(ext) == before
    free_ext(ext)


# ---------------------------------------------------------------- C: exhaustive trees
BATCH = r'''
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
'''


def _count(levels):
    d = 1
    for _ in range(levels):
        o = 5 + d
        d = o * (o + 1) // 2
    return d


def _count_slice(levels):
    return _count(levels - 1) * 5


@pytest.mark.parametrize("levels,mode", [(1, ""), (2, "")] + ([(3, "slice")] if PROVE else [])
                         + ([(3, "")] if os.environ.get("INV2_FULL3") == "1" else []))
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
    subprocess.run([sys.executable, "-I", str(batch), str(levels), str(base), str(srcf), str(outp), mode],
                   check=True, timeout=14400 if PROVE else 300)
    res = json.loads(outp.read_text())
    assert res["trees"] == (_count_slice(levels) if mode else _count(levels))
    assert res["bad"] == 0, res["examples"]
    if PROVE:
        shutil.copy(outp, os.environ.get("INV2_OUT", "/tmp") + f"/fs_exhaustive_{levels}{mode}.json")


# ---------------------------------------------------------------- D: cross-device (real image)
DEVICE = os.environ.get("INV2_DEVICE") == "1"  # hdiutil attach takes 40-180 s on M1: opt in
needs_dev = pytest.mark.skipif(not DEVICE, reason="set INV2_DEVICE=1 (real disk image, slow attach)")


@pytest.fixture(scope="module")
def mounted():
    base = Path(tempfile.mkdtemp(prefix="inv2fs-dev-"))
    top = base / "top"
    mnt = top / "sub" / "mnt"
    mnt.mkdir(parents=True)
    img = base / "x.dmg"
    subprocess.run(["hdiutil", "create", "-size", "5m", "-fs", "HFS+", "-volname", "inv2fs", str(img)],
                   check=True, capture_output=True, timeout=300)
    try:
        r = subprocess.run(["hdiutil", "attach", "-nobrowse", "-mountpoint", str(mnt), str(img)],
                           capture_output=True, timeout=300)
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
                os.chflags(os.path.join(d, n), 0)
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
    os.chflags(mnt / "locked", stat.UF_IMMUTABLE)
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
        assert os.lstat(mnt / "locked").st_flags & stat.UF_IMMUTABLE
        assert (top / "sub" / "plain").read_text() == "p"
    finally:
        _reset_mount(mnt)


@needs_dev
@pytest.mark.xfail(strict=True, reason="COUNTEREXAMPLE FS-020-dev: a uchg flag on the root of a mounted "
                   "foreign device is cleared (run_scrub_unlock.py:152 unlock(name) runs before the "
                   "st_dev check at :153); repro_fs020_dev() below")
def test_fs020_mountpoint_root_is_touched_before_device_check_observation(mounted):
    """D2 repro_fs020_dev: the other device's ROOT entry (the mount point) goes through unlock() before the
    st_dev comparison (script lines 152-154); this records whether a uchg on the volume root is cleared."""
    top, mnt, base = mounted
    try:
        os.chflags(mnt, stat.UF_IMMUTABLE)
    except OSError as exc:
        pytest.skip(f"cannot set uchg on volume root: {exc}")
    try:
        before = os.lstat(mnt).st_flags
        r = run_unlock(top)
        after = os.lstat(mnt).st_flags
        assert r.returncode != 0
        print("MOUNT_ROOT_FLAGS before/after", before, after)
        assert after == before, "walker cleared flags on another device's root"
    finally:
        try:
            os.chflags(mnt, 0)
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
    r = subprocess.run([sys.executable, "-I", str(h), str(srcf), str(top), "1000", "30"],
                       capture_output=True, timeout=60, env={})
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
    assert run_unlock(top, nodes=5).returncode != 0          # entry budget exhausted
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
    assert run_unlock(link_top).returncode != 0               # top is a symlink: refused
    assert run_unlock(tmp_path / "missing").returncode != 0
    (tmp_path / "file").write_text("x")
    assert run_unlock(tmp_path / "file").returncode != 0
    assert snapshot_all(ext) == before
    free_ext(ext)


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
    att = subprocess.Popen([sys.executable, "-I", str(swap), str(top), str(ext), "6"], start_new_session=True)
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

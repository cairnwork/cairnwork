# ruff: noqa: E501  (test-only long lines; split from test_inv2_fs_unlock.py)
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
import subprocess
import sys

import pytest
from _inv2_fs_common import free_ext, make_ext, snapshot_all

from cairnwork.run_scrub_unlock import UNLOCK_SOURCE

pytestmark = pytest.mark.skipif(sys.platform != "darwin", reason="macOS libSystem walker")
# ---------------------------------------------------------------- A: static whitelist
OS_PATH_CALLS_ALLOWED = {  # os.<name> used by the walker, each audited below
    "lstat",
    "lchflags",
    "rename",
    "chmod",
    "access",
    "open",
    "fstat",
    "scandir",
    "fchdir",
    "chdir",
    "fsencode",
    "urandom",
    "path",
    "O_RDONLY",
    "O_DIRECTORY",
    "O_NOFOLLOW",
    "close",
    "W_OK",
    "X_OK",
}


def test_fs020_static_only_whitelisted_os_attributes():
    """A: the closed set of os.* attributes in the walker; no os.stat/chflags/chown/utime/walk/
    listdir/path.realpath/open-by-name-without-NOFOLLOW exists in the source."""
    tree = ast.parse(UNLOCK_SOURCE)
    used = {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "os"
    }
    assert used <= OS_PATH_CALLS_ALLOWED, used - OS_PATH_CALLS_ALLOWED
    # os.path.* is used only for join
    pathattrs = {
        n.attr
        for n in ast.walk(tree)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Attribute)
        and n.value.attr == "path"
    }
    assert pathattrs == {"join"}
    # every os.open/chmod/access/scandir call: flags / follow_symlinks keyword audited
    for n in ast.walk(tree):
        if (
            isinstance(n, ast.Call)
            and isinstance(n.func, ast.Attribute)
            and isinstance(n.func.value, ast.Name)
            and n.func.value.id == "os"
        ):
            f = n.func.attr
            kws = {k.arg: ast.unparse(k.value) for k in n.keywords}
            if f in ("chmod", "access"):
                assert kws.get("follow_symlinks") == "False", ast.unparse(n)
            if f == "open":
                assert ast.unparse(n.args[1]) == "DIR", ast.unparse(n)
    # the attempt()-wrapped calls pass os.chmod/os.lchflags/os.rename (not stat/chflags)
    assert "DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW" in UNLOCK_SOURCE


# ---------------------------------------------------------------- B: dynamic call log
LOGGER = r"""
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
"""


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
    subprocess.run(
        [sys.executable, "-I", str(harness), str(srcf), str(logp), str(top), "500000", "30"],
        check=True,
        capture_output=True,
        timeout=120,
        env={},
    )
    data = json.loads(logp.read_text())
    assert data["rc"] == 0
    log = data["log"]
    names = {c[0] for c in log}
    forbidden = {
        "stat",
        "chflags",
        "listdir",
        "unlink",
        "rmdir",
        "chown",
        "lchown",
        "utime",
        "symlink",
        "link",
        "mkdir",
        "readlink",
        "remove",
        "truncate",
    }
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

"""The venv the setup scripts build is readable by the verifier account's group, whatever is
already in uv's cache.

A release that was not cached was downloaded under the script's umask 027 and hard-linked into the
venv with the cache's group, so the account could not import it (CI, pygments 2.21.1).

These run the real scripts into a throwaway root and need zsh, uv and the network. They never use
the account: the mark is what puts them in the two pull-request jobs that have zsh.
"""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest

pytestmark = pytest.mark.verifier_account

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return setgid_root(tmp_path)


def setgid_root(tmp_path: Path) -> Path:
    """A setgid root in a group that is not the one new files elsewhere get, as after setup."""
    spare = [g for g in os.getgroups() if g not in (os.getegid(), tmp_path.stat().st_gid)]
    assert spare, "needs a second group to tell the root's group from the cache's"
    root = tmp_path / "root"
    root.mkdir()
    os.chown(root, -1, spare[0])
    root.chmod(0o2750)
    return root


def environment(tmp_path: Path, root: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("UV_")}
    env["UV_CACHE_DIR"] = str(tmp_path / "cache")
    env["UV_LINK_MODE"] = "hardlink"  # the failing case on every platform; the scripts override it
    env["UV_PYTHON_INSTALL_BIN"] = "0"
    env["CAIRNWORK_VERIFIER_ROOT"] = str(root)
    return env


def run(args: list[str], env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(args, env=env, capture_output=True, text=True, timeout=600, check=False)


def closed_to_the_account(root: Path, venv: Path) -> list[str]:
    """Paths the group cannot read, or that are group-writable or open to other users."""
    gid = root.stat().st_gid
    bad = []
    for path in [venv, *venv.rglob("*")]:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode):
            continue
        need = 0o050 if stat.S_ISDIR(info.st_mode) else 0o040
        if info.st_gid != gid or info.st_mode & need != need or info.st_mode & 0o027:
            bad.append(f"{oct(info.st_mode)} {info.st_gid} {path}")
    return bad


@pytest.mark.parametrize("cached_under", [None, 0o077], ids=["no-cache", "strict-umask-cache"])
def test_the_verifier_venv_is_group_readable(tmp_path, root, cached_under):
    env = environment(tmp_path, root)
    if cached_under is not None:
        old = os.umask(cached_under)
        try:
            warm = str(tmp_path / "warm")
            assert run(["uv", "venv", "--python", "3.13", warm], env).returncode == 0
            install = ["uv", "pip", "install", "--python", f"{warm}/bin/python", "pytest"]
            assert run(install, env).returncode == 0
        finally:
            os.umask(old)
    built = run(["zsh", str(SCRIPTS / "setup_verifier_python.sh")], env)
    assert built.returncode == 0, built.stderr
    assert closed_to_the_account(root, root / "venv") == []


def test_a_file_the_account_cannot_read_fails_the_setup(tmp_path, root):
    env = environment(tmp_path, root)
    script = ["zsh", str(SCRIPTS / "setup_verifier_python.sh")]
    assert run(script, env).returncode == 0
    broken = next((root / "python").rglob("os.py"))
    # bytecode the owner wrote under a strict umask is not a reason to fail
    private = broken.parent / "__pycache__" / "private.pyc"
    private.parent.mkdir(exist_ok=True)
    private.write_bytes(b"")
    private.chmod(0o600)
    assert run(script, env).returncode == 0
    broken.chmod(0o600)
    again = run(script, env)
    assert again.returncode == 1
    assert "cannot read these files" in again.stderr and str(broken) in again.stderr


def test_the_target_venv_is_group_readable(tmp_path, root):
    env = environment(tmp_path, root)
    clone = tmp_path / "clone"
    clone.mkdir()
    (clone / "pyproject.toml").write_text(
        '[project]\nname = "target"\nversion = "0"\nrequires-python = ">=3.13"\n'
        'dependencies = ["pytest"]\n'
    )
    assert run(["uv", "lock", "--directory", str(clone)], env).returncode == 0
    built = run(["zsh", str(SCRIPTS / "setup_target_venv.sh"), str(clone), "t"], env)
    assert built.returncode == 0, built.stderr
    assert closed_to_the_account(root, root / "venvs" / "t") == []

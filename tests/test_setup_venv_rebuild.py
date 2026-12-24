"""A venv rebuild that fails, or is stopped, leaves the working venv and uv's cache as they were.

Offline: the real scripts and the real uv, with stub wheels and a copy of a managed Python. The
account is never used; the mark is what puts these in the two pull-request jobs that have zsh.
"""

from __future__ import annotations

import base64
import contextlib
import hashlib
import os
import shutil
import signal
import subprocess
import sys
import time
import tomllib
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from test_setup_venv_modes import SCRIPTS, closed_to_the_account, run, setgid_root

pytestmark = pytest.mark.verifier_account

PACKAGES = tomllib.loads((SCRIPTS.parent / "uv.lock").read_text())["package"]
LOCKED = {p["name"]: p["version"] for p in PACKAGES if p["name"] in ("pytest", "pluggy")}
# uv, except that it can fail one subcommand, hang at `pip install` (and say so in $HOLD), or
# signal the script that called it
SHIM = """#!/bin/sh
[ -z "$HUSH" ] || exec 2>/dev/null
[ "$1" != "$FAIL" ] || { [ -z "$HOLD" ] || : > "$HOLD"; exit 2; }
if [ "$1 $2" = "pip install" ] && [ -n "$HOLD" ]; then : > "$HOLD"; exec sleep 5; fi
"$REAL_UV" "$@" || exit $?
if [ "$1 $2" = "pip install" ] && [ -n "$SIGNAL" ]; then kill -"$SIGNAL" "$PPID"; fi
"""


@dataclass
class Setup:
    tmp: Path
    root: Path
    script: list[str]
    venv: Path
    env: dict[str, str]
    before: dict = field(default_factory=dict)  # the built venv, in the shared setups


# rm, except that removing the venv itself (the restore) can fail or signal the script
RM_SHIM = """#!/bin/sh
for last; do :; done
case "$last" in */venv|*/venvs/t)
    [ "$SECOND" != FAIL ] || exit 1
    [ -z "$SECOND" ] || kill -"$SECOND" 0;;  # the whole process group, as Ctrl-C does
esac
exec /bin/rm "$@"
"""
# run the script on a terminal of its own and close that terminal once uv hangs
TERMINAL = """import os, pty, sys, time
hold, *script = sys.argv[1:]
pid, fd = pty.fork()
if pid == 0:
    os.execvp(script[0], script)
os.set_blocking(fd, False)
end = time.monotonic() + 120
while not os.path.exists(hold) and time.monotonic() < end:
    try:
        os.read(fd, 4096)
    except OSError:
        pass
    time.sleep(0.01)
os.close(fd)
print(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]))
"""


def wheel(folder: Path, name: str, version: str, requires: str = "") -> None:
    info = f"{name}-{version}.dist-info"
    main = f"def main():\n    print('{name} {version}')\n"
    files = {
        f"{name}/__init__.py": f"__version__ = '{version}'\n{main}",
        f"{info}/METADATA": f"Metadata-Version: 2.1\nName: {name}\nVersion: {version}\n{requires}",
        f"{info}/WHEEL": "Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
        f"{info}/entry_points.txt": f"[console_scripts]\n{name} = {name}:main\n",
    }
    record = [
        f"{path},sha256={base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode().rstrip('=')},{len(text)}"
        for path, text in files.items()
    ]
    files[f"{info}/RECORD"] = "\n".join([*record, f"{info}/RECORD,,"]) + "\n"
    with zipfile.ZipFile(folder / f"{name}-{version}-py3-none-any.whl", "w") as archive:
        for path, text in files.items():
            archive.writestr(path, text)


@pytest.fixture(scope="module")
def python_seed(tmp_path_factory) -> Path:
    """A managed Python 3.13: this host's, or (on a bare runner) one downloaded once."""
    find = ["uv", "python", "find", "--managed-python", "--no-project", "3.13"]
    found = subprocess.run(find, capture_output=True, text=True, check=False)
    if found.returncode == 0:
        return Path(found.stdout.strip()).resolve().parent.parent
    seed = tmp_path_factory.mktemp("seed")
    install = ["uv", "python", "install", "3.13", "--install-dir", str(seed), "--no-bin"]
    subprocess.run(install, check=True)
    return next(p for p in seed.glob("cpython-3.13.*") if not p.is_symlink())


def prepare(kind: str, tmp: Path, seed: Path) -> Setup:
    """Everything a setup script needs under `tmp`; nothing has been built yet."""
    root, wheels, shim = setgid_root(tmp), tmp / "wheels", tmp / "shim"
    wheels.mkdir()
    shim.mkdir()
    wheel(wheels, "pytest", LOCKED["pytest"], "Requires-Dist: pluggy\n")
    wheel(wheels, "pluggy", LOCKED["pluggy"])
    for name, text in (("uv", SHIM), ("rm", RM_SHIM)):
        (shim / name).write_text(text)
        (shim / name).chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("UV_")}
    env |= {
        "PATH": f"{shim}:{env['PATH']}",
        "REAL_UV": shutil.which("uv") or "uv",
        "SIGNAL": "",
        "FAIL": "",
        "HUSH": "",
        "HOLD": "",
        "SECOND": "",
        "UV_CACHE_DIR": str(tmp / "cache"),
        "UV_LINK_MODE": "hardlink",  # the scripts must override it
        "UV_OFFLINE": "1",
        "UV_NO_INDEX": "1",
        "UV_FIND_LINKS": str(wheels),
        "UV_PYTHON_INSTALL_BIN": "0",
        "CAIRNWORK_VERIFIER_ROOT": str(root),
    }
    python = root / "python" / seed.name
    python.mkdir(parents=True)
    copy = f'umask 027 && cp -R "{seed}/." "{python}" && chmod -R g+rX "{python}"'
    subprocess.run(["sh", "-c", copy], check=True)
    if kind == "verifier":
        script = ["zsh", str(SCRIPTS / "setup_verifier_python.sh")]
        return Setup(tmp, root, script, root / "venv", env)
    clone = tmp / "clone"
    clone.mkdir()
    (clone / "pyproject.toml").write_text(
        '[project]\nname = "target"\nversion = "0"\nrequires-python = ">=3.13"\n'
        'dependencies = ["pytest"]\n'
    )
    assert run(["uv", "lock", "--directory", str(clone)], env).returncode == 0
    script = ["zsh", str(SCRIPTS / "setup_target_venv.sh"), str(clone), "t"]
    return Setup(tmp, root, script, root / "venvs/t", env)


@pytest.fixture(params=["verifier", "target"])
def fresh(request, tmp_path, python_seed) -> Setup:
    return prepare(request.param, tmp_path, python_seed)


@pytest.fixture(scope="module", params=["verifier", "target"])
def kept(request, tmp_path_factory, python_seed) -> Setup:
    """A built venv that every failing rebuild must leave alone, so the failures share it."""
    s = prepare(request.param, tmp_path_factory.mktemp(request.param), python_seed)
    built = run(s.script, s.env)
    assert built.returncode == 0, built.stderr
    (s.venv / "old-marker").write_text("old")  # a file only the old venv has
    (s.venv / "old-marker").chmod(0o640)
    s.before.update(snapshot(s.venv))
    return s


def offline_and_empty(s: Setup) -> dict[str, str]:
    """The same environment with nothing to install from: `uv pip install` fails."""
    (s.tmp / "none").mkdir(exist_ok=True)
    return s.env | {"UV_FIND_LINKS": str(s.tmp / "none"), "UV_CACHE_DIR": str(s.tmp / "cold")}


def snapshot(top: Path) -> dict[str, tuple[int, int, bytes]]:
    found = {}
    for path in [top, *top.rglob("*")]:
        info = path.lstat()
        if path.is_symlink():
            content = os.readlink(path).encode()
        else:
            content = path.read_bytes() if path.is_file() else b""
        found[str(path.relative_to(top))] = (info.st_mode, info.st_gid, content)
    return found


def unchanged(s: Setup) -> None:
    assert snapshot(s.venv) == s.before
    ran = run([str(s.venv / "bin/pytest")], dict(os.environ))  # its shebang names the venv
    assert ran.stdout.strip() == f"pytest {LOCKED['pytest']}", ran.stderr
    assert leftovers(s.venv) == []


def leftovers(venv: Path) -> list[str]:
    return [p.name for p in venv.parent.glob(f".{venv.name}.*")]


def test_a_failed_install_keeps_the_old_venv(kept):
    again = run(kept.script, offline_and_empty(kept))
    unchanged(kept)
    assert again.returncode != 0
    assert "did not finish" in again.stderr and "restored the previous" in again.stderr
    assert run(kept.script, kept.env | {"FAIL": "pip"}).returncode == 2  # uv's own code
    unchanged(kept)


@pytest.mark.parametrize("broken", ["unreadable", "group", "directory"])
def test_a_failed_check_keeps_the_old_venv(kept, broken):
    victim = next((kept.root / "python").rglob("os.py"))
    if broken == "directory":
        victim = victim.parent / "json"
    info = victim.stat()
    try:
        if broken == "unreadable":
            victim.chmod(0o600)
        elif broken == "group":
            assert kept.tmp.stat().st_gid != kept.root.stat().st_gid
            os.chown(victim, -1, kept.tmp.stat().st_gid)
        else:
            victim.chmod(0o740)
        again = run(kept.script, kept.env)
    finally:
        os.chown(victim, -1, info.st_gid)
        victim.chmod(info.st_mode & 0o7777)
    unchanged(kept)
    assert again.returncode == 1
    assert "cannot read these files" in again.stderr and str(victim) in again.stderr


@pytest.mark.parametrize(("name", "code"), [("TERM", 143), ("INT", 130), ("HUP", 129)])
def test_a_signal_keeps_the_old_venv(kept, name, code):
    again = run(kept.script, kept.env | {"SIGNAL": name})
    unchanged(kept)
    assert again.returncode == code, again.stderr


def stderr_gone(s: Setup, env: dict[str, str], how: str) -> int:
    """Run with a stderr that is closed, or a pipe whose reader has left. uv's own output is
    dropped so that it gets as far as with a working stderr."""
    env = env | {"HUSH": "1"}
    if how == "closed":
        return run(["sh", "-c", 'exec "$@" 2>&-', "sh", *s.script], env).returncode
    reader, writer = os.pipe()
    os.close(reader)
    try:
        quiet = {"stdout": subprocess.DEVNULL, "stderr": writer}
        return subprocess.run(s.script, env=env, timeout=600, check=False, **quiet).returncode
    finally:
        os.close(writer)


@pytest.mark.parametrize("how", ["closed", "pipe"])
def test_a_failed_install_with_stderr_gone_keeps_the_old_venv(kept, how):
    code = stderr_gone(kept, offline_and_empty(kept), how)
    unchanged(kept)
    assert code != 0


def test_a_failed_check_with_stderr_gone_keeps_the_old_venv(kept):
    victim = next((kept.root / "python").rglob("os.py"))
    mode = victim.stat().st_mode & 0o7777
    try:
        victim.chmod(0o600)
        code = stderr_gone(kept, kept.env, "pipe")
    finally:
        victim.chmod(mode)
    unchanged(kept)
    assert code != 0


def wait_for(happened) -> None:
    end = time.monotonic() + 120
    while not happened():
        assert time.monotonic() < end, "it never happened"
        time.sleep(0.01)


def test_closing_the_terminal_during_install_keeps_the_old_venv(kept, tmp_path):
    hold = tmp_path / "hold"
    terminal = [sys.executable, "-c", TERMINAL, str(hold), *kept.script]
    done = run(terminal, kept.env | {"HOLD": str(hold)})
    unchanged(kept)
    assert done.stdout.strip() == "129", done.stderr


def test_ctrl_c_on_a_piped_run_keeps_the_old_venv(kept, tmp_path):
    hold = tmp_path / "hold"
    reader, writer = os.pipe()
    cat = subprocess.Popen(["cat"], stdin=reader, stdout=subprocess.DEVNULL)
    script = subprocess.Popen(
        kept.script,
        env=kept.env | {"HOLD": str(hold)},
        stdout=writer,
        stderr=writer,
        start_new_session=True,
    )
    os.close(reader)
    os.close(writer)
    try:
        wait_for(hold.exists)  # uv is running
        cat.send_signal(signal.SIGINT)  # Ctrl-C reaches `| cat` too; let it be gone first
        cat.wait(timeout=60)
        os.killpg(script.pid, signal.SIGINT)
        code = script.wait(timeout=120)
    finally:
        cat.kill()
        script.kill()
    unchanged(kept)
    assert code != 0


def test_a_second_signal_does_not_stop_the_restore(kept):
    env = kept.env | {"SIGNAL": "TERM", "SECOND": "TERM"}
    own_group = {"start_new_session": True, "capture_output": True, "text": True}
    again = subprocess.run(kept.script, env=env, timeout=600, check=False, **own_group)
    unchanged(kept)
    assert again.returncode == 143, again.stderr


def test_the_restore_does_not_wait_for_a_stderr_nobody_reads(kept, tmp_path):
    reader, writer = os.pipe()
    os.set_blocking(writer, False)
    with contextlib.suppress(BlockingIOError):
        while True:
            os.write(writer, b"x")
    os.set_blocking(writer, True)
    hold = tmp_path / "hold"
    env = kept.env | {"HUSH": "1", "FAIL": "pip", "HOLD": str(hold)}
    script = subprocess.Popen(kept.script, env=env, stdout=subprocess.DEVNULL, stderr=writer)
    os.close(writer)
    try:
        old = kept.venv.parent / f".{kept.venv.name}.old"
        wait_for(hold.exists)  # the old venv is aside by now
        wait_for(lambda: (kept.venv / "old-marker").exists() and not old.exists())
    finally:
        while os.read(reader, 65536):  # let it print and end
            pass
        os.close(reader)
        script.wait(timeout=120)
    unchanged(kept)


def test_a_restore_that_fails_says_where_the_old_venv_is(kept):
    again = run(kept.script, kept.env | {"FAIL": "pip", "SECOND": "FAIL"})
    old = kept.venv.parent / f".{kept.venv.name}.old"
    assert again.returncode == 2, again.stderr
    assert f"the previous venv is in {old}" in again.stderr
    assert run(kept.script, kept.env | {"FAIL": "python"}).returncode != 0  # recovers first
    unchanged(kept)


def test_variables_from_the_environment_are_not_removed(fresh):
    folder, file = fresh.tmp / "keep-dir", fresh.tmp / "keep-file"
    folder.mkdir()
    file.write_text("keep")
    inherited = {"VENV_AT": str(folder), "VENV_HAD": "0", "VENV_TMP": str(file)}
    assert run(fresh.script, fresh.env | inherited | {"FAIL": "python"}).returncode == 2
    assert folder.is_dir() and file.exists()


def test_the_next_run_recovers_from_sigkill(kept):
    assert run(kept.script, kept.env | {"SIGNAL": "KILL"}).returncode == -9
    assert run(kept.script, offline_and_empty(kept)).returncode != 0  # fails too, after recovering
    unchanged(kept)


def test_a_failed_first_build_leaves_no_venv(fresh):
    assert run(fresh.script, fresh.env | {"SIGNAL": "TERM"}).returncode == 143
    assert not fresh.venv.exists()


def test_a_rebuild_swaps_in_a_locked_venv_and_leaves_the_cache_alone(fresh):
    wheel(fresh.tmp / "wheels", "pluggy", "999.0")  # newer than uv.lock allows
    venv, env = fresh.venv, fresh.env
    # the old venv: hard links into the cache, as a venv built before #2209 has
    python = next((fresh.root / "python").glob("cpython-*/bin/python3.13"))
    assert run(["uv", "venv", "--python", str(python), str(venv)], env).returncode == 0
    old = ["uv", "pip", "install", "--python", str(venv / "bin/python")]
    assert run([*old, f"pytest=={LOCKED['pytest']}", "pluggy==999.0"], env).returncode == 0
    cache = fresh.tmp / "cache"
    assert any(p.lstat().st_nlink > 1 for p in cache.rglob("*.py"))
    (venv / "old-marker").write_text("old")
    before = {p: v for p, v in snapshot(cache).items() if "pluggy" in p or "pytest" in p}
    built = run(fresh.script, env)
    assert built.returncode == 0, built.stderr
    assert not (venv / "old-marker").exists()
    assert leftovers(venv) == []
    assert closed_to_the_account(fresh.root, venv) == []
    assert [p for p in venv.rglob("*.py") if p.stat().st_nlink > 1] == []
    after = snapshot(cache)
    assert {p: after.get(p) for p in before} == before
    if "verifier" in fresh.script[1]:  # a target's versions are its own lock's
        show = "import pluggy, pytest; print(pytest.__version__, pluggy.__version__)"
        versions = run([str(venv / "bin/python"), "-c", show], env).stdout.split()
        assert versions == [LOCKED["pytest"], LOCKED["pluggy"]]

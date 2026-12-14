"""Reuse a repository's configuration listing while every file it reads is unchanged.

gitcmd lists a repository's configuration before every git command, to turn off the hooks and
filters it declares (#737). That listing depends only on the environment, the git program and
the files git reads for it: the system and global files (as ``git var`` names them), the
repository's ``.git`` entry, ``commondir``, ``HEAD``, ``config`` and ``config.worktree``, and
any other file a listing named as an origin. A listing is reused only while a fingerprint of
all of them (identity, owner, size, both times and a SHA-256 of the content) equals the one
taken both before and after the listing ran. A listing with an include is never reused (an
included file that does not exist yet would not be watched), nor one whose output or origins
cannot be read. Anything unexpected means a fresh listing, never a reused one.
"""

from __future__ import annotations

import hashlib
import os
import re
import stat
import subprocess
from collections import OrderedDict
from pathlib import Path
from threading import Lock

_ENTRIES = 256
_MAX_FILE = 1 << 20
_MAX_MORE = 16
_VAR_ENV = ("HOME", "XDG_CONFIG_HOME")  # with every GIT_* variable: what git var reads
# GIT_* variables that leave alone which repository git finds; any other (GIT_DIR,
# GIT_COMMON_DIR, GIT_OBJECT_DIRECTORY, GIT_CEILING_DIRECTORIES, ...) means no plan
_PLAIN_GIT_ENV = frozenset(
    ("GIT_TERMINAL_PROMPT", "GIT_ALLOW_PROTOCOL", "GIT_NO_LAZY_FETCH", "GIT_SSH_COMMAND")
    + ("GIT_INDEX_FILE", "GIT_CONFIG_GLOBAL", "GIT_CONFIG_SYSTEM", "GIT_CONFIG_NOSYSTEM")
)
_HEX_HEAD = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
_lock = Lock()
_listings: OrderedDict[tuple, tuple[tuple[str, ...], tuple, tuple[str, ...]]] = OrderedDict()
_config_files: dict[tuple, tuple[str, ...]] = {}  # git var: system and global, per environment
_more: set[str] = set()  # origins no plan names (a vendor's built-in file), watched from then on


class _Unknown(Exception):
    """A watched path is neither absent, a directory nor a small regular file."""


def reuse(exe: str, repo: Path | str, env: dict[str, str]) -> tuple[str, ...] | None:
    """The options of a kept listing whose files are all as they were, else None."""
    with _lock:
        kept = _listings.get(_key(exe, repo, env))
    if kept is None:
        return None
    paths, seen, options = kept
    return options if _fingerprint(paths) == seen else None


def watch(exe: str, repo: Path | str, env: dict[str, str]) -> tuple | None:
    """Fingerprint taken just before a listing, or None when its files cannot all be named."""
    paths = _plan(exe, Path(repo), env)
    seen = None if paths is None else _fingerprint(paths)
    if seen is None or _plan(exe, Path(repo), env) != paths:  # .git or commondir moved meanwhile
        return None
    return paths, seen


def keep(before, exe: str, repo: Path | str, env: dict[str, str], output: list[str], options):
    """Keep a listing (``--show-origin --null --name-only``) if nothing it read changed."""
    if before is None:
        _learn_files(exe, env)
        return
    if len(output) % 2 == 0 or output[-1]:  # not origin/key pairs and a final NUL
        return
    origins, keys = set(output[0:-1:2]), output[1:-1:2]
    if any(k.split(".", 1)[0].lower() in ("include", "includeif") for k in keys):
        return
    if not all(o.startswith("file:") for o in origins):
        return
    paths, seen = before
    named = {os.path.realpath(p) for p in paths}
    extra = {os.path.realpath(os.path.join(repo, o[5:])) for o in origins} - named
    if extra:  # watched from the next listing on; kept listings did not watch them: drop them
        with _lock:
            if len(_more | extra) <= _MAX_MORE:
                _more.update(extra)
                _listings.clear()
        return
    if _fingerprint(paths) != seen:
        return
    with _lock:
        _listings[_key(exe, repo, env)] = (paths, seen, tuple(options))
        while len(_listings) > _ENTRIES:
            _listings.popitem(last=False)


def _key(exe: str, repo: Path | str, env: dict[str, str]) -> tuple:
    return exe, os.fspath(repo), tuple(sorted(env.items()))


def _var_key(exe: str, env: dict[str, str]) -> tuple:
    kept = sorted((k, v) for k, v in env.items() if k.startswith("GIT_") or k in _VAR_ENV)
    return exe, tuple(kept)


def _learn_files(exe: str, env: dict[str, str]) -> None:
    """Ask git once per environment which system and global files it reads."""
    key = _var_key(exe, env)
    with _lock:
        if key in _config_files or "GIT_CONFIG_NOSYSTEM" in env:
            return
    found: list[str] = []
    for name in ("GIT_CONFIG_SYSTEM", "GIT_CONFIG_GLOBAL"):
        try:
            done = subprocess.run(  # noqa: S603 - fixed git argv, no shell
                [exe, "-C", os.sep, "var", name], capture_output=True, timeout=30, env=env
            )
        except (OSError, subprocess.SubprocessError):
            return
        lines = os.fsdecode(done.stdout).splitlines()
        if not lines or not all(os.path.isabs(p) for p in lines) or done.returncode != 0:
            return
        found.extend(lines)
    with _lock:
        _config_files[key] = tuple(found)


def _plan(exe: str, repo: Path, env: dict[str, str]) -> tuple[str, ...] | None:
    with _lock:
        files = _config_files.get(_var_key(exe, env))
        more = tuple(sorted(_more))
    if any(k.startswith("GIT_") and k not in _PLAIN_GIT_ENV for k in env):
        return None
    local = _local(repo)
    if files is None or local is None:
        return None
    return tuple(dict.fromkeys((*files, *local, *more)))


def _local(repo: Path) -> tuple[str, ...] | None:
    """Paths that decide which repository git finds at ``repo`` and what its config holds."""
    dot = repo / ".git"
    try:
        if dot.is_dir():
            gitdir = dot
        else:
            text = os.fsdecode(_content(dot))
            if not text.startswith("gitdir: "):
                return None
            gitdir = repo / text[len("gitdir: ") :].rstrip()
        common = gitdir
        if (gitdir / "commondir").exists():
            common = gitdir / os.fsdecode(_content(gitdir / "commondir")).rstrip()
        if not _a_repository(gitdir, common):  # git would look elsewhere: the root, a parent
            return None
    except (OSError, _Unknown):
        return None
    paths = (dot, gitdir / "commondir", gitdir / "HEAD", gitdir / "config.worktree", gitdir)
    return tuple(map(str, (*paths, common / "config", common / "objects", common / "refs", repo)))


def _a_repository(gitdir: Path, common: Path) -> bool:
    """What git asks of a directory before it reads its config (setup.c is_git_directory).

    Its mode, owner and access are fingerprinted (see _one), so a change ends any reuse."""
    head = gitdir / "HEAD"
    if head.is_symlink() or not all(os.access(common / d, os.X_OK) for d in ("objects", "refs")):
        return False
    text = os.fsdecode(_content(head)).rstrip("\n")
    return text.startswith("ref: refs/") or _HEX_HEAD.fullmatch(text) is not None


def _content(path: Path) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise _Unknown(path)
        return _read(fd)
    finally:
        os.close(fd)


def _read(fd: int) -> bytes:
    chunks, size = [], 0
    while chunk := os.read(fd, 1 << 16):
        chunks.append(chunk)
        size += len(chunk)
        if size > _MAX_FILE:
            raise _Unknown(fd)
    return b"".join(chunks)


def _fingerprint(paths: tuple[str, ...]) -> tuple | None:
    try:
        return tuple(_one(p) for p in paths)
    except _Unknown:
        return None


def _one(path: str) -> tuple | None:
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_CLOEXEC)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:  # unreadable, a symlink loop: cannot say it is unchanged
        raise _Unknown(path) from exc
    try:
        st = os.fstat(fd)
        if stat.S_ISDIR(st.st_mode):
            access = tuple(os.access(path, m) for m in (os.R_OK, os.W_OK, os.X_OK))  # ACLs
            return ("dir", st.st_dev, st.st_ino, st.st_uid, st.st_mode, access)
        if path == os.devnull and stat.S_ISCHR(st.st_mode):
            return ("null", st.st_rdev)
        if not stat.S_ISREG(st.st_mode):
            raise _Unknown(path)
        digest = hashlib.sha256(_read(fd)).digest()
        times = (st.st_mtime_ns, st.st_ctime_ns)
        return ("file", st.st_dev, st.st_ino, st.st_uid, st.st_mode, st.st_size, times, digest)
    finally:
        os.close(fd)

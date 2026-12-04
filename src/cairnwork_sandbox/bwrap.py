"""Linux bubblewrap (bwrap) confinement for running untrusted candidate code.

The policy is a read-only bind of the whole root plus read-write binds for the write roots, with a
fresh /dev and /proc, every namespace unshared (so no network), all capabilities dropped and nested
user namespaces disabled. No network namespace covers connect() to a pathname socket, so /run,
/tmp, /var/tmp, /var/run are private read-only tmpfs trees per run (``bwrap_private``, #391).
Credential directories under $HOME are emptied with a tmpfs, credential files and root-equivalent
daemon sockets (Docker, Podman, containerd, system D-Bus, LXD, Incus) are replaced by /dev/null at
their real path. See docs/SECURITY.md for the full set.
Trade-off (docs/SECURITY.md): the whole root stays readable, so everything the running account
(the launching one, or the dedicated verifier account) can read is readable inside; only the named
credential list is masked. Other users' 0700 homes are protected by POSIX permissions. Not complete
read isolation: a pathname socket outside the private trees (/var/lib, a home, /srv) stays
connectable if that account may.

On Ubuntu 24.04+ ``kernel.apparmor_restrict_unprivileged_userns`` leaves a new user namespace
without capabilities, so a fresh ``/proc`` or a bind fails; lifting it, or an AppArmor profile that
grants ``userns``, makes confinement work.

``available()`` probes with a real run (user and pid namespace, every capability dropped, nested
userns disabled, root bound read-only, a fresh ``/proc``, then ``true``): the real policy's
hardening, always with ``/proc`` (a probe without it passes where a nested ``/proc`` fails). When
bwrap is missing or broken, callers run nothing (no unconfined fallback).
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import unicodedata
from functools import lru_cache
from pathlib import Path

from cairnwork_sandbox.backend import Policy, SandboxError
from cairnwork_sandbox.bwrap_inner import inner_link_masks
from cairnwork_sandbox.bwrap_links import mask_target
from cairnwork_sandbox.bwrap_private import private_flags
from cairnwork_sandbox.bwrap_reach import account_may_traverse, first_unreachable_dir
from cairnwork_sandbox.shm import shm_flags, shm_unavailable_reason

NAME = "bwrap"

_SAFE = re.compile(r"^/[A-Za-z0-9 _./+@~-]*$")
_TOO_BROAD = (
    "/",
    "/home",
    "/tmp",
    "/var",
    "/var/tmp",
    "/usr",
    "/etc",
    "/opt",
    "/srv",
    "/root",
    "/run",
    "/var/run",
)  # noqa: S108
_CRED_DIRS = (
    ".ssh",
    ".aws",
    ".gnupg",
    ".config",
    ".docker",
    ".kube",
    ".claude",
    ".codex",
    ".gemini",
    ".nexus",
    ".local/state",
    ".local/share/keyrings",  # gnome-keyring login keyring
    ".terraform.d",
)
_CRED_FILES = (
    ".netrc",
    ".git-credentials",  # plaintext git tokens
    ".npmrc",  # npm publish token
    ".pypirc",  # PyPI token
    ".pgpass",  # PostgreSQL password file
    ".my.cnf",  # MySQL client password
    ".vault-token",  # HashiCorp Vault token
    ".Xauthority",  # X11 cookie: reaching the X server lets a process inject input / run commands
)
# Root-equivalent daemon sockets: a read-only bind does not stop ``connect()`` to a pathname
# AF_UNIX socket, so each existing one's real path gets /dev/null. Those under /run stay listed
# though the private /run hides it (#391): one may link to a socket outside it (Colima).
_RUN_SOCKETS = "docker.sock podman/podman.sock containerd/containerd.sock dbus/system_bus_socket"
_DANGEROUS_SOCKETS = (
    *(f"{run}/{sock}" for run in ("/run", "/var/run") for sock in _RUN_SOCKETS.split()),
    "/run/incus/unix.socket",
    "/var/snap/lxd/common/lxd/unix.socket",  # LXD: root-equivalent (launch a privileged container)
    "/var/lib/lxd/unix.socket",
    "/var/lib/incus/unix.socket",  # Incus (the LXD fork): same root-equivalence
)

# Unshare a user + pid namespace, drop all capabilities, disable nested userns, bind the root
# read-only, mount a fresh /proc, run true. Exit 0 means bwrap can build a confining namespace
# here with the real policy's hardening flags (a build that rejects one fails the probe).
_PROBE = (
    "--unshare-pid",
    "--unshare-user",
    "--cap-drop",
    "ALL",
    "--disable-userns",  # match the real policy: a setuid bwrap that rejects this fails the probe
    "--ro-bind",
    "/",
    "/",
    "--proc",
    "/proc",
    "true",
)


SHM_NOTE_PREFIX = "shm withheld: "


@lru_cache(maxsize=1)
def bwrap_path() -> str | None:
    """Absolute path to bwrap, or None when it is not installed (backend then unavailable).

    A relative result (a relative ``PATH`` entry) is refused: ``wrap`` runs with ``cwd`` set to the
    candidate's checkout, so ``bin/bwrap`` would be a program the candidate planted.
    """
    found = shutil.which("bwrap")
    if found is None or not os.path.isabs(found):
        return None
    return os.path.realpath(found)


@lru_cache(maxsize=1)
def available() -> bool:
    """True only if bwrap can create a confining namespace here, probed with a real run.

    Fails closed on anything unexpected (missing binary, error, timeout): the caller then
    runs nothing rather than falling back to an unconfined run.
    """
    binary = bwrap_path()
    if binary is None:
        return False
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv built from constants
            [binary, *_PROBE], capture_output=True, timeout=10, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def _safe(path: Path | str) -> str:
    """The real path, checked so it cannot add or rewrite a line of the policy."""
    real = os.path.realpath(path)
    if not _SAFE.fullmatch(real):  # match() + '$' would accept a trailing newline
        raise SandboxError(f"path {real!r} has characters not allowed in a policy")
    return real


def _safe_link(path: Path | str) -> str:
    """``_safe`` for a link target (#423): also ``():`` and non-ASCII letters, marks, digits."""
    real = os.path.realpath(path)  # an embedded NUL raises ValueError: also a refusal
    rest = "".join("a" if ord(c) > 127 and unicodedata.category(c)[0] in "LMN" else c for c in real)
    if not re.fullmatch(r"/[A-Za-z0-9 _./+@~():-]*", rest):
        raise SandboxError(f"path {real!r} has characters not allowed in a policy")
    return real


def _require_narrow(root: str, real_home: str) -> None:
    """A write root may not be '/', a system or temp root, $HOME, or any ancestor of $HOME."""
    if root in _TOO_BROAD or root == real_home or real_home.startswith(root.rstrip("/") + "/"):
        raise SandboxError(f"root {root!r} is too broad for a sandbox policy")


def cache_dirs(roots: tuple[Path, ...]) -> tuple[Path, ...]:
    """#2051: existing ``__pycache__`` dirs below each root (itself too), not symlinks; policy()
    freezes them because a mount cannot cover a dir made later. A root of '/' is refused."""
    top = {Path(_safe(root)) for root in roots}
    if Path("/") in top:
        raise SandboxError("no_cache_under '/' would bind every cache dir; name the checkout")
    found = {p for r in top for p in (r, *r.rglob("__pycache__")) if p.name == "__pycache__"}
    return tuple(sorted(p for p in found if p.is_dir() and not p.is_symlink()))


def build_policy(
    read_roots: tuple[Path, ...],
    write_roots: tuple[Path, ...],
    home: Path | None = None,
    mask_home_credentials: bool = True,
    no_cache_under: tuple[Path, ...] = (),
) -> Policy:
    """bwrap flags, one argv element per line; later flags override earlier ones.

    ``mask_home_credentials`` true is the launching-account path: every existing credential is
    masked. False is the verifier account (#84): only credential paths it can reach are masked
    (``bwrap_reach``), since a tmpfs over an unresolvable path fails with EPERM (#358). Private
    trees and socket masks always apply; on the account path an unreachable socket's closed
    directory gets a tmpfs (#482, #1472).
    """
    real_home = _safe(home or Path.home())
    # read_roots are validated, never emitted: the root is already bound read-only (no extra scope
    # as in Seatbelt). This rejects a malformed path early; a mask must not hide one (#378).
    reads = [_safe(root) for root in read_roots]
    writes = [_safe(root) for root in write_roots]
    for root in writes:
        _require_narrow(root, real_home)
    flags = [
        "--unshare-all",
        # --unshare-all is only --unshare-user-try; --disable-userns needs the hard --unshare-user.
        "--unshare-user",
        "--new-session",
        "--die-with-parent",
        "--cap-drop",
        "ALL",
        "--disable-userns",
        "--ro-bind",
        "/",
        "/",
        "--dev",
        "/dev",
        "--proc",
        "/proc",
        *shm_flags(bwrap_path() or ""),
    ]
    # The private trees go first, so the write binds and masks below land on top of it (#391).
    private, remount = private_flags(reads, writes, mask_home_credentials)
    flags += private
    for root in writes:
        flags += ["--bind", root, root]
    for cache in map(
        _safe, no_cache_under
    ):  # read-only over a committed cache dir; kept in a rename
        flags += ["--ro-bind", cache, cache]
    # Mask only credential paths that exist (a bind over an absent path fails on the read-only
    # root) and, off the owner path, only those the account uid can both reach and read.
    masks, mask_notes = _credential_masks(real_home, mask_home_credentials, writes, reads)
    flags += masks
    # Mask existing daemon sockets at the canonical path; off the owner path hide a closed dir.
    masked_socks: set[str] = set()
    for sock in _DANGEROUS_SOCKETS:
        real = _safe(sock) if os.path.exists(sock) else None
        if not real or real in masked_socks:
            continue
        # Unreachable now is no proof for the run: a mode change before the mount (#1472) would
        # open it, so the first closed directory is hidden by a read-only tmpfs instead.
        closed = None if mask_home_credentials else first_unreachable_dir(os.path.dirname(real))
        if closed in masked_socks:
            continue
        if closed and any(r == closed or r.startswith(f"{closed}/") for r in (*reads, *writes)):
            closed = ""  # tmpfs would hide a root bound above: no mask, as before (#1472)
        if closed != "":
            masked_socks.update({real, closed or real})
            flags += (
                ["--perms", "0555", "--tmpfs", closed]
                if closed
                else ["--ro-bind", "/dev/null", real]
            )
    flags += remount  # last: the private trees turn read-only once everything is mounted on them
    reason = shm_unavailable_reason(bwrap_path() or "")
    notes = ((f"{SHM_NOTE_PREFIX}{reason}",) if reason else ()) + mask_notes
    extra = (True, no_cache_under) if no_cache_under else ()  # rebuild args, 4 when unused
    inputs = (read_roots, write_roots, home, mask_home_credentials, *extra)
    return Policy("\n".join(flags) + "\n", notes, inputs)


def _credential_masks(
    home: str, owner: bool, writes: list[str], reads: list[str]
) -> tuple[list[str], tuple[str, ...]]:
    """The credential masks under ``home`` (#341, #378), then the outside targets of the links in
    the credential directories (#377), all through the one ``mask_target`` rule."""

    def mask(path: str, check=_safe) -> list[str]:
        return mask_target(path, home, writes, reads, _TOO_BROAD, check)

    flags = [flag for rel in _home_cred_masks(home, owner) for flag in mask(f"{home}/{rel}")]
    cred_dirs = [f"{home}/{rel}" for rel in _CRED_DIRS]
    inner, notes = inner_link_masks(
        cred_dirs, owner, flags, lambda p: mask(p, _safe_link), writes + reads
    )
    return flags + inner, notes


def _home_cred_masks(real_home: str, owner: bool) -> list[str]:
    """The relative path of each existing credential path under ``real_home`` to mask.

    ``owner`` true (the owner runs the sandbox): every existing credential path, since the owner
    can mount over any path in their own home. False (the dedicated account, a different uid):
    only the paths that uid can resolve to mount over without EPERM — which are exactly the ones
    that can leak to it. Read bits are not consulted: masking any reachable path is harmless, and
    reasoning about them per path is error-prone (a ``0711`` directory still leaks a known file)."""
    masks: list[str] = []
    for rel in _CRED_DIRS + _CRED_FILES:
        if not os.path.lexists(f"{real_home}/{rel}"):
            continue
        if owner or _account_can_reach(real_home, rel):
            masks.append(rel)
    return masks


def _account_can_reach(real_home: str, rel: str) -> bool:
    """True if the verifier process may resolve ``real_home/rel`` to mount over it: bwrap mounts as
    the verifier uid with its own groups, so every directory from ``/`` down to the real target's
    parent must be one it may enter (``bwrap_reach``: ``o+x``, ``g+x`` on a group holding another
    user than the owner — a home given group ``cairnwork`` included — or a POSIX ACL). The target
    is resolved with ``realpath``, inside or outside the home: an outside one (``.ssh ->
    /srv/creds``) is read through its own path, so the home's mode does not protect it (#358). One
    behind a directory the account cannot enter is not masked, since binding over it would EPERM
    and fail the run. The target's own read bits are not consulted: a reachable path is masked
    whatever its mode. A selected target is masked at its real path (#341), or refused by
    ``mask_target`` as on the owner path (a system root, the home, a write root or an ancestor of
    either, or a dangling link: in the home when the account can enter it, outside it when the
    account can reach its parent)."""
    literal = f"{real_home}/{rel}"
    try:
        real = os.path.realpath(literal)
        if real.startswith(f"{real_home}/") and not os.path.exists(real):  # dangling, in home
            return account_may_traverse(real_home)
    except OSError:
        return False
    return account_may_traverse(os.path.dirname(real))


def _binary() -> str:
    binary = bwrap_path()
    if binary is None:
        raise SandboxError("bwrap is not installed")
    return binary


def wrap(argv: list[str], policy_path: Path) -> list[str]:
    binary = _binary()
    flags = [line for line in Path(policy_path).read_text(encoding="utf-8").splitlines() if line]
    return [binary, *flags, "--", *argv]


def unconfined(argv: list[str]) -> list[str]:
    """Through the bwrap binary but not isolated (the verifier account's sudoers rule only
    permits the bwrap binary, not argv itself)."""
    return [_binary(), "--bind", "/", "/", "--dev", "/dev", "--", *argv]


class BwrapBackend:
    """The Backend interface over this module. Methods look module functions up at call time,
    so a test that monkeypatches ``available`` here changes what callers see."""

    name = NAME
    masked_home_paths: tuple[str, ...] = _CRED_DIRS + _CRED_FILES
    # A credential path reached through a symlink is masked at its real target (#339, #341).
    masks_link_targets = True

    def available(self) -> bool:
        return available()

    def policy(
        self,
        read_roots: tuple[Path, ...],
        write_roots: tuple[Path, ...],
        home: Path | None = None,
        mask_home_credentials: bool = True,
        allow_ipc: bool = True,
        no_cache_under: tuple[Path, ...] = (),
    ) -> Policy:
        # allow_ipc is ignored (#311): --unshare-all gives every run its own IPC namespace and --dev
        # a fresh /dev, so /dev/shm (POSIX semaphores, shared memory) is new per run, never shared.
        return build_policy(
            read_roots, write_roots, home, mask_home_credentials, cache_dirs(no_cache_under)
        )

    def wrap(self, argv: list[str], policy_path: Path) -> list[str]:
        return wrap(argv, policy_path)

    def unconfined(self, argv: list[str]) -> list[str]:
        return unconfined(argv)


BACKEND = BwrapBackend()

"""macOS Seatbelt (sandbox-exec) confinement for running untrusted candidate code.

Rules learned from Nexus-new (docs/LESSONS_FROM_NEXUS.md; knowledge
nexus/research/2026-10-19-layer1-policy-sandbox-L1):

- default deny; reads only from an allow-list (system libraries, the Python
  installation, the checkout); writes only to the checkout and a per-run
  directory; no network; credential stores denied again as the last rules;
- the binary is called by absolute path and probed with a real run;
  when it is missing or broken the caller must fail closed (``available``
  returns False and nothing runs unconfined);
- every path is resolved to its real path (``/tmp`` and ``/var`` are symlinks)
  and checked for characters that could rewrite the policy;
- ``/dev/null`` must be writable or pytest dies with INTERNALERROR.

Known gap: a confined process can still read the arguments and environment of
other processes run by the same user (sysctl KERN_PROCARGS2); no Seatbelt rule
tried blocked it. Running under a separate uid does: see cairnwork/verifier_account.py.

File metadata (stat) is readable everywhere: Python cannot start without it.
That leaks names, sizes and times, not contents. Seatbelt is a macOS tool
Apple documents as legacy; it confines, it is not a portable production sandbox.
"""

from __future__ import annotations

import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from cairnwork_sandbox.backend import Policy, SandboxError

SANDBOX_EXEC = "/usr/bin/sandbox-exec"
_SAFE = re.compile(r"^/[A-Za-z0-9 _./+@~-]*$")
TIMEZONE_DATA = "/private/var/db/timezone"  # zoneinfo, localtime: tz/<any version>/ (#802)
SYSTEM_READ_SUBPATHS = ("/usr/lib", "/usr/share", "/System/Library", "/dev", TIMEZONE_DATA)
# /usr/bin/shasum is a perl script: perl must read it, or every verifier that hashes a file
# fails with "Can't open perl script". Exactly these two literal paths (council action 3, C1);
# the rest of /usr/bin stays unreadable (tests/test_seatbelt_shasum.py).
SHASUM_SCRIPTS = ("/usr/bin/shasum", "/usr/bin/shasum5.34")
# stdlib mimetypes.init() opens this public system file if it exists and does not catch
# PermissionError, so a package that calls mimetypes.init() at import fails collection (#1997).
# Exactly this one literal realpath (Seatbelt matches the resolved path, so /etc/... reads are
# covered too); no wildcard, no subpath, no wider /etc read.
MIME_TYPES_FILES = ("/private/etc/apache2/mime.types",)
SYSTEM_READ_LITERALS = (
    "/",
    "/private/etc/localtime",
    "/private/etc/passwd",
    "/private/etc/hosts",  # localhost resolves; other names still fail: no network (#802)
    "/usr/bin/env",
    *SHASUM_SCRIPTS,
    *MIME_TYPES_FILES,
)
# Where xcodebuild records that the Xcode license was accepted; a full Xcode's tools
# refuse to run without reading it. It holds no user data.
XCODE_LICENSE_PLIST = "/Library/Preferences/com.apple.dt.Xcode.plist"
DEVICE_WRITES = ("/dev/null", "/dev/tty", "/dev/dtracehelper")
CREDENTIAL_HOME_PATHS = (
    ".ssh", ".aws", ".gnupg", ".netrc", ".config", ".docker", ".kube", "Library/Keychains",
    "Library/Application Support", ".claude", ".codex", ".gemini", ".nexus", ".local/state",
)  # fmt: skip


# Seatbelt calls its policy a profile; the type is the backend-neutral Policy.
Profile = Policy


@lru_cache(maxsize=1)
def available() -> bool:
    """True only if /usr/bin/sandbox-exec runs a permitted command and refuses a denied one."""
    if not os.access(SANDBOX_EXEC, os.X_OK):
        return False
    allowed = _probe("(version 1) (allow default)")
    denied = _probe("(version 1) (deny default)")
    return allowed == 0 and denied not in (None, 0)


def _probe(policy: str) -> int | None:
    """Exit code of /usr/bin/true under policy; a working sandbox must refuse when denied."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            [SANDBOX_EXEC, "-p", policy, "/usr/bin/true"],
            capture_output=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return done.returncode


def _sem_rule_from_probes(regex_rule: str, baseline: int | None, regex: int | None) -> str:
    """Pick the semaphore rule from the two probe exit codes (pure, so it is testable).

    Only a *confirmed* regex rejection (the baseline policy runs, the regex policy gets a
    definite non-zero exit) falls back to the broad (allow ipc-posix-sem). A probe that could
    not run or was inconclusive (None: timeout/OSError; or a failing baseline) fails closed:
    no semaphore rule at all, so semaphores stay denied.
    """
    if regex == 0:
        return regex_rule
    if baseline == 0 and regex is not None:
        return "(allow ipc-posix-sem)"
    return ""


@lru_cache(maxsize=1)
def posix_sem_rule() -> str:
    """The narrowest rule allowing multiprocessing's POSIX named semaphores.

    CPython names them /mp-<random>. If sandbox-exec definitely rejects the regex form on
    this host, fall back to (allow ipc-posix-sem); if the probe is inconclusive, allow nothing.
    """
    regex_rule = '(allow ipc-posix-sem (ipc-posix-name-regex #"^/mp-"))'
    if not os.access(SANDBOX_EXEC, os.X_OK):
        return regex_rule
    baseline = _probe("(version 1) (allow default)")
    regex = _probe(f"(version 1) (allow default) {regex_rule}")
    return _sem_rule_from_probes(regex_rule, baseline, regex)


def sbpl_path(path: Path | str) -> str:
    """The real path, checked so it cannot break out of an SBPL string."""
    real = os.path.realpath(path)
    if not _SAFE.fullmatch(real):  # match() + '$' would accept a trailing newline
        raise SandboxError(f"path {real!r} has characters not allowed in a profile")
    return real


# Only the two standard places: the Command Line Tools, or an Xcode app bundle.
_DEVELOPER_DIR = re.compile(
    r"/Library/Developer/CommandLineTools|/Applications/Xcode[A-Za-z0-9._-]*\.app/Contents/Developer"
)


@lru_cache(maxsize=1)
def developer_dirs() -> tuple[str, ...]:
    """The active developer directory (read-only): /usr/bin/git and friends are xcrun
    shims that load their tools from it, so without it no test can run git. For a full
    Xcode the whole .app is readable: its tools load frameworks from SharedFrameworks."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["/usr/bin/xcode-select", "-p"], capture_output=True, text=True, timeout=10,
            check=False,
        )  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return ()
    real = os.path.realpath(done.stdout.strip()) if done.returncode == 0 else ""
    if not _DEVELOPER_DIR.fullmatch(real) or not os.path.isdir(real):
        return ()
    return (real.removesuffix("/Contents/Developer"),)


LIBINFO_RULE = '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo"))'
LIBINFO_NOTE = "user-record lookup withheld: directory search path is not exactly /Local/Default"


def _local_directory_only() -> bool:
    """True only if ``dscl /Search -read /`` has one ``SearchPath:`` and one ``CSPSearchPath:``
    line, each exactly ``/Local/Default``, and no continuation line; anything else (or an error,
    timeout) is False (#527).
    Not cached: a host can join a directory between runs."""
    try:
        done = subprocess.run(  # noqa: S603 - fixed argv
            ["/usr/bin/dscl", "/Search", "-read", "/"],
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    lines = done.stdout.splitlines()
    return (
        done.returncode == 0
        and not any(ln[:1].isspace() for ln in lines)
        and all(
            [ln[len(k) :].strip() for ln in lines if ln.startswith(k)] == ["/Local/Default"]
            for k in ("SearchPath:", "CSPSearchPath:")
        )
    )


def _pyc_under(root: Path, tail: str = r".*\.pyc$") -> str:
    """#368: a filter for every ``*.pyc`` below root (#2051: tail selects ``__pycache__``). Bytecode
    the run writes is never read back, so a redirected sys.pycache_prefix cannot load a forged pyc
    it removes before the after-run scan. Seatbelt matches a symlink by its target: none may be
    created under a .pyc name, none unlinked (RENAME_SWAP). '.' and '+' need regex escaping."""
    escaped = re.sub(r"([.+])", r"\\\1", sbpl_path(root))
    return f'(regex #"^{escaped}/{tail}")'


def build_profile(
    read_roots: tuple[Path, ...],
    write_roots: tuple[Path, ...],
    home: Path | None = None,
    allow_ipc: bool = True,
) -> Profile:
    """Default-deny profile: reads from system + read_roots, writes to write_roots only.

    ``allow_ipc`` covers POSIX/SysV IPC only. False (the blackbox run, #311) drops the semaphore
    rule, so deny-by-default refuses every IPC operation: the run can neither create nor open a
    named semaphore, POSIX shared memory or an existing SysV object. The trailing ``(deny
    ipc*)`` only states that; the dropped rule is what does it. What no profile closes on macOS:
    these namespaces are global, a lookup of an absent name fails (ENOENT) before the sandbox is
    asked (EPERM), and creating a new SysV object is not mediated, so whether a name or key
    exists stays observable (docs/SECURITY.md, #316). The user-record lookup (``libinfo``, #527)
    is allowed in every profile when ``_local_directory_only()`` holds, else noted (unhashed)."""
    real_home = sbpl_path(home or Path.home())
    for root in (*read_roots, *write_roots):
        _require_narrow(sbpl_path(root), real_home)
    reads = [f'(subpath "{sbpl_path(p)}")' for p in (*read_roots, *write_roots)]
    writes = [f'(subpath "{sbpl_path(p)}")' for p in write_roots]
    pycs = [_pyc_under(p) for p in write_roots]
    denied = [f'(subpath "{real_home}/{rel}")' for rel in CREDENTIAL_HOME_PATHS]
    user_record = _local_directory_only()
    lines = [
        "(version 1)",
        "(deny default)",
        "(allow process-fork)",
        "(allow process-exec)",
        "(allow signal (target same-sandbox))",
        "(allow sysctl-read)",
        posix_sem_rule() if allow_ipc else "",
        "(allow file-read-metadata)",
        "(allow file-read*",
        *[f'  (subpath "{p}")' for p in SYSTEM_READ_SUBPATHS],
        *[f'  (literal "{p}")' for p in SYSTEM_READ_LITERALS],
        *[f'  (subpath "{p}")' for p in developer_dirs()],
        *[f'  (literal "{XCODE_LICENSE_PLIST}")' for p in developer_dirs() if p.endswith(".app")][
            :1
        ],
        *[f"  {rule}" for rule in reads],
        ")",
        "(allow file-write*",
        *[f'  (literal "{p}")' for p in DEVICE_WRITES],
        *[f"  {rule}" for rule in writes],
        ")",
        *[f"(deny file-read-data {rule})" for rule in pycs],
        *[f"(deny file-write-create (require-all {rule} (vnode-type SYMLINK)))" for rule in pycs],
        *[f"(deny file-write-unlink {rule})" for rule in pycs],
        *[f"(deny file-write* {_pyc_under(p, r'(.*/)?__pycache__(/.*)?$')})" for p in write_roots],
        *([LIBINFO_RULE] if user_record else []),
        "(deny network*)",
        *([] if allow_ipc else ["(deny ipc*)"]),
        "(deny file-read* file-write*",
        *[f"  {rule}" for rule in denied],
        ")",
    ]
    return Profile("\n".join(lines) + "\n", () if user_record else (LIBINFO_NOTE,))


_TOO_BROAD = (
    "/", "/Users", "/Users/Shared", "/private", "/private/var", "/private/var/folders", "/var",
    "/var/folders", "/private/tmp", "/tmp", "/opt", "/opt/homebrew", "/usr", "/usr/local",
)  # fmt: skip


def _require_narrow(root: str, real_home: str) -> None:
    """A root may not be '/', $HOME, a temp root, or any ancestor of $HOME."""
    if root in _TOO_BROAD or root == real_home or real_home.startswith(root.rstrip("/") + "/"):
        raise SandboxError(f"root {root!r} is too broad for a sandbox profile")


def wrap(argv: list[str], profile_path: Path) -> list[str]:
    return [SANDBOX_EXEC, "-f", str(profile_path), *argv]


ALLOW_ALL = "(version 1) (allow default)"


class SeatbeltBackend:
    """The Backend interface over this module. Methods look the module functions up at call
    time, so a test that monkeypatches e.g. ``available`` here changes what callers see."""

    name = "seatbelt"
    masked_home_paths: tuple[str, ...] = CREDENTIAL_HOME_PATHS
    run_env = (("USER", "cairnwork"), ("LOGNAME", "cairnwork"))  # getpass.getuser(): a constant

    def available(self) -> bool:
        return available()

    def policy(
        self,
        read_roots: tuple[Path, ...],
        write_roots: tuple[Path, ...],
        home: Path | None = None,
        mask_home_credentials: bool = True,
        allow_ipc: bool = True,
    ) -> Policy:
        # Seatbelt is default-deny (allow-list): the owner's home is unreadable whether or not
        # the explicit credential denies are present, and they mount nothing, so there is no
        # EPERM under the dedicated account. mask_home_credentials is accepted for the Backend
        # protocol and intentionally ignored (macOS behaviour is unchanged on either path);
        # allow_ipc is used (#311).
        return build_profile(read_roots, write_roots, home, allow_ipc)

    def wrap(self, argv: list[str], policy_path: Path) -> list[str]:
        return wrap(argv, policy_path)

    def unconfined(self, argv: list[str]) -> list[str]:
        return [SANDBOX_EXEC, "-p", ALLOW_ALL, *argv]


BACKEND = SeatbeltBackend()

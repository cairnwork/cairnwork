"""Feature detection for Git's global no-lazy-fetch option (#489)."""

from __future__ import annotations

import functools
import os
import shutil
import subprocess
import sys


class GitVersionError(Exception):
    """Git is missing or does not support the global ``--no-lazy-fetch`` option."""


_TIMEOUT = 10


@functools.cache
def git_executable() -> str:
    """Resolve and cache the absolute Git executable used by probes and commands."""
    found = shutil.which("git")
    if found is None:
        raise GitVersionError("git executable not found; requires Git supporting --no-lazy-fetch")
    path = os.path.abspath(found)  # absolute, symlinks kept (a multi-call binary keys on its name)
    return _past_xcrun_shim(path)


_XCRUN_SHIM = "/usr/bin/git"


def _past_xcrun_shim(path: str) -> str:
    """On macOS, resolve the /usr/bin/git xcrun trampoline once to the real developer-tools Git.

    The trampoline re-resolves the active developer directory on every call (about 6 ms each,
    and the verifier spawns git hundreds of times); the binary it lands on is the same one
    returned here. Any doubt keeps the trampoline, exactly as before.
    """
    if sys.platform != "darwin" or path != _XCRUN_SHIM:
        return path
    try:
        out = subprocess.run(
            ["/usr/bin/xcrun", "--find", "git"],
            capture_output=True,
            text=True,
            timeout=_TIMEOUT,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return path
    real = out.stdout.strip()
    if out.returncode != 0 or not os.path.isabs(real) or real == path:
        return path
    if not (os.path.isfile(real) and os.access(real, os.X_OK)):
        return path
    return real


@functools.cache
def require_no_lazy_fetch() -> None:
    """Fail closed unless this Git accepts ``--no-lazy-fetch`` as a global option."""
    executable = git_executable()
    try:
        result = subprocess.run(
            [executable, "--no-lazy-fetch", "version"],
            capture_output=True,
            check=False,
            timeout=_TIMEOUT,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise GitVersionError(
            "could not verify Git support for global --no-lazy-fetch; refusing to run git"
        ) from exc
    if result.returncode != 0:
        raise GitVersionError("requires Git supporting global --no-lazy-fetch; refusing to run git")

"""Verifier sandbox policy (#2051: deny writes to existing checkout caches; scan leftovers)."""

from __future__ import annotations

import os
import sys
from pathlib import Path, PurePath

from cairnwork import pytest_config
from cairnwork_sandbox.backend import SandboxError


def run_policy(backend, python, ini, private, checkout, run_dir, account):
    try:
        return backend.policy(
            read_roots=(*pytest_config.interpreter_roots(python), ini, private / "guard"),
            write_roots=(checkout.parent, run_dir),
            mask_home_credentials=account is None,  # account uid can't enter the owner's home
            no_cache_under=(checkout,),
        )
    except RecursionError as exc:  # Path.rglob on Python 3.11
        raise SandboxError("the checkout has directories nested too deep for a policy") from exc


def _cache_part(path: str) -> bool:
    return any(part.casefold() == "__pycache__" for part in PurePath(path).parts)


def _nested(a: str, b: str) -> bool:  # casefold: APFS ignores case, so /USERS/... is /Users/...
    a, b = a.casefold(), b.casefold()
    return os.path.commonpath((a, b)) in (a, b)


# Roots no verifier can write to; a link that leaves the checkout is exempt only under one of them.
READ_ONLY_ROOTS = ("/usr", "/bin", "/sbin", "/lib", "/lib32", "/lib64", "/etc", "/opt", "/System")


def _fold_case() -> bool:  # only APFS ignores case; on Linux ``/w/CO`` is not ``/w/co``
    return sys.platform == "darwin"


def _inside(root: str, target: str) -> bool:  # one way: the target is the checkout or in it
    if _fold_case():
        root, target = root.casefold(), target.casefold()
    return os.path.commonpath((root, target)) == root


def cache_links(checkout: Path, write_roots: tuple[Path, ...] = ()) -> tuple[str, ...]:
    """#2077: every symlink in the checkout that is, sits in, or points into a ``__pycache__`` (any
    case), or that leaves the checkout for a write root (``pkg -> ../outside``), an ancestor of one
    or a path inside one. The sandbox's cache denial covers real cache directories in the checkout
    only (bwrap binds directories, Seatbelt matches the resolved path), so bytecode written through
    such a link would land in a writable directory. Reported as checkout changes, so no run of such
    a checkout passes; a walk that cannot finish is reported too (fail closed). ``.git`` is not
    walked."""
    found: list[str] = []
    try:
        real_root = os.path.realpath(checkout)
        writable = [os.path.realpath(r) for r in write_roots]
        for top, dirs, files in os.walk(checkout, onerror=_raise):  # never follows a link
            dirs[:] = [d for d in dirs if not (top == str(checkout) and d == ".git")]
            for name in (*dirs, *files):
                path = os.path.join(top, name)
                rel = os.path.relpath(path, checkout)
                if not os.path.islink(path):
                    continue
                target = os.path.realpath(path)
                real = os.path.relpath(target, real_root)
                # fail closed (#2077): any link leaving the checkout, unless under a read-only root
                out = not _inside(real_root, target) and (
                    any(_nested(w, target) for w in writable)
                    or not any(_inside(r, target) for r in READ_ONLY_ROOTS)
                )
                if out or any(map(_cache_part, (rel, os.readlink(path), real))):
                    found.append(f"cache symlink {rel}")
    except (OSError, ValueError, RecursionError) as exc:  # too deep for os.walk on Python 3.11
        return (f"cache symlink scan failed: {type(exc).__name__}",)
    return tuple(sorted(found))


def _raise(exc: OSError) -> None:
    raise exc

"""Whether the verifier account may enter a directory, for account-mode credential masks (#93, #341,
#358). Enterable unless shown otherwise: ``o+x``; ``g+x`` with a group holding another user; ``u+x``
when the owner is neither root nor the operator; or any POSIX ACL. Errs toward masking: an
over-mask fails at mount (EPERM), an under-mask leaks the credential.
"""

from __future__ import annotations

import errno
import grp
import os
import pwd
import stat
from pathlib import Path

_ACL = "system.posix_acl_access"


def account_may_traverse(directory: str) -> bool:
    """Every directory from ``/`` down to ``directory`` is one the account may enter."""
    return first_unreachable_dir(directory) is None


def first_unreachable_dir(directory: str) -> str | None:
    """None when the account may traverse to ``directory``; else the first directory on the way it
    may not enter (its parent is enterable, so a mask can be mounted on it: #1472); ``""`` when no
    mask can name one. ``lstat``: a symlink or a stat error (bar a refusal below an enterable
    parent) is ``""``."""
    current = ""
    for part in Path(directory).parts:
        current = os.path.join(current, part) if current else part
        try:
            info = os.lstat(current)
        except PermissionError:  # the owner's bits shut it out below an enterable parent: unknown
            return None if current != part else ""
        except OSError:
            return ""
        if not stat.S_ISDIR(info.st_mode):
            return ""
        if not _may_enter(current, info):
            return current
    return None


def _may_enter(path: str, info: os.stat_result) -> bool:
    if info.st_mode & 0o001 or (info.st_mode & 0o100 and info.st_uid not in (0, os.geteuid())):
        return True
    if info.st_mode & 0o010 and _group_has_others(info):
        return True
    return _has_acl(path)


def _group_has_others(info: os.stat_result) -> bool:
    """A user other than the directory's owner is in its group: a listed member, or a user whose
    primary group it is. Unknown group or owner, or an unlistable user table or one lacking the
    owner (NSS/LDAP enumeration off), counts as yes."""
    try:
        members = grp.getgrgid(info.st_gid).gr_mem
        owner = pwd.getpwuid(info.st_uid).pw_name
        users = pwd.getpwall()
    except (KeyError, OSError):
        return True
    if any(member != owner for member in members) or all(u.pw_uid != info.st_uid for u in users):
        return True
    return any(u.pw_gid == info.st_gid and u.pw_uid != info.st_uid for u in users)


def _has_acl(path: str) -> bool:
    """The directory has a POSIX access ACL, or reading its xattrs fails; no xattrs means no ACL."""
    listxattr = getattr(os, "listxattr", None)
    if listxattr is None:
        return False
    try:
        return _ACL in listxattr(path, follow_symlinks=False)
    except OSError as err:
        return err.errno not in (errno.ENOTSUP, errno.EOPNOTSUPP)

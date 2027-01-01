"""The macOS process table of the survivor sweep, read from the kernel instead of ``/bin/ps``.

``confined`` started ``/bin/ps -axwwE -o pid=,pgid=,uid=,stat=,command=`` at every look (and
``ps -p`` to re-read a hidden process): a process of its own each time, about 70 ms, a dozen
looks per verification. ps gets every column from two sysctls, which this module reads the
same way: ``KERN_PROC`` (``KERN_PROC_ALL``, or ``KERN_PROC_PID`` for a re-read) gives each
process's pid, process group (``e_pgid``), effective uid (``e_ucred.cr_uid``) and state;
``KERN_PROCARGS2`` gives its arguments and environment. The rows keep ps's meaning:

* a zombie (state ``SZOMB``, ps's ``Z``) is left out;
* the words are those ps prints for the process: the argument strings and then the environment
  strings up to the empty one that ends it, split at spaces, a byte outside printable ASCII
  written as ps writes it (``\\ooo``); the exec path and the NULs after it are skipped as ps
  skips them;
* the words are None ("hidden", ps's ``(name)``) when ``KERN_PROCARGS2`` refuses (another
  user's process, one that is starting) or holds no string;
* a table that cannot be read is None: unknown, which the sweep counts as a survivor. There is
  no second look (#114), only the resize ps also does when processes started between sizing
  the buffer and filling it.
"""

from __future__ import annotations

import ctypes
import errno
import functools
import re
import struct
import sys

from cairnwork import proc_cwd

Row = tuple[int, int, int, "set[str] | None"]

_CTL_KERN, _KERN_PROC, _KERN_PROC_ALL, _KERN_PROC_PID, _KERN_PROCARGS2 = 1, 14, 0, 1, 49
# struct kinfo_proc (<sys/sysctl.h>, LP64): its size and the offsets of kp_proc.p_stat,
# kp_proc.p_pid, kp_eproc.e_ucred.cr_uid and kp_eproc.e_pgid (offsetof, Apple clang, arm64)
_KINFO_SIZE, _P_STAT, _P_PID, _CR_UID, _E_PGID = 648, 36, 40, 420, 564
_SZOMB = 5  # <sys/proc.h>
_RESIZES = 3
_SLACK = 64  # processes that may start between sizing the buffer and filling it


def table() -> list[Row] | None:
    """[(pid, pgid, effective uid, words or None)] of every process but zombies, by ascending
    pid as ps lists them (the kernel answers newest first; a sweep that met a child before its
    parent let the parent exit unnamed); None when the table cannot be read."""
    raw = _kinfo((_CTL_KERN, _KERN_PROC, _KERN_PROC_ALL))
    return (sorted(_rows(raw), key=lambda row: row[0]) or None) if raw is not None else None


def reread(pids: set[int]) -> dict[int, set[str] | None] | None:
    """{pid: words or None} of those still running (zombies are gone); None if unknown."""
    found: dict[int, set[str] | None] = {}
    for pid in sorted(pids):
        raw = _kinfo((_CTL_KERN, _KERN_PROC, _KERN_PROC_PID, pid))
        if raw is None:
            return None
        found.update((row[0], row[3]) for row in _rows(raw) if row[0] == pid)
    return found


def _kinfo(names: tuple[int, ...]) -> bytes | None:
    """The kinfo_proc records a KERN_PROC sysctl answers, or None."""
    mib = (ctypes.c_int * len(names))(*names)
    try:
        lib = _lib()
        for _ in range(_RESIZES):
            size = ctypes.c_size_t(0)
            if lib.sysctl(mib, len(names), None, ctypes.byref(size), None, 0) != 0:
                return None
            size.value += _SLACK * _KINFO_SIZE
            buf = ctypes.create_string_buffer(size.value)
            if lib.sysctl(mib, len(names), buf, ctypes.byref(size), None, 0) == 0:
                raw = ctypes.string_at(buf, size.value)
                return raw if len(raw) % _KINFO_SIZE == 0 else None
            if ctypes.get_errno() != errno.ENOMEM:
                return None
    except (OSError, AttributeError, ValueError):
        return None
    return None


def _rows(raw: bytes) -> list[Row]:
    rows: list[Row] = []
    for at in range(0, len(raw), _KINFO_SIZE):
        if raw[at + _P_STAT] == _SZOMB:
            continue
        (pid,) = struct.unpack_from("=i", raw, at + _P_PID)
        (uid,) = struct.unpack_from("=I", raw, at + _CR_UID)
        (pgid,) = struct.unpack_from("=i", raw, at + _E_PGID)
        rows.append((pid, pgid, uid, _words(pid)))
    return rows


@functools.cache
def _lib():
    return proc_cwd._system()


@functools.cache
def _args_buffer(size: int):
    return ctypes.create_string_buffer(size)


def _words(pid: int) -> set[str] | None:
    try:
        size = proc_cwd._argmax()
        if not size or size <= 0:
            return None
        buf, length = _args_buffer(size), ctypes.c_size_t(size)
        mib = (ctypes.c_int * 3)(_CTL_KERN, _KERN_PROCARGS2, pid)
        if _lib().sysctl(mib, 3, buf, ctypes.byref(length), None, 0) != 0:
            return None
        raw = ctypes.string_at(buf, length.value)
    except (OSError, AttributeError, ValueError):
        return None
    return _parse(raw)


def _parse(raw: bytes) -> set[str] | None:
    """The words ps prints from a KERN_PROCARGS2 buffer (int argc, the exec path, NULs, argc
    argument strings, the environment up to an empty string); None when it holds none."""
    if len(raw) < 4:
        return None
    argc = int.from_bytes(raw[:4], sys.byteorder, signed=True)
    end = raw.find(b"\0", 4)
    if argc <= 0 or end < 0:
        return None
    at = end
    while at < len(raw) and raw[at] == 0:  # ps skips every NUL after the exec path
        at += 1
    strings = raw[at:].split(b"\0")
    if len(strings) < 2:  # no terminated string
        return None
    kept = strings[:argc]
    for item in strings[argc:-1]:
        if not item:
            break
        kept.append(item)
    words = {word for item in kept for word in _vis(item).split(" ") if word}
    return words or None


_ESCAPED = re.compile(rb"[^\x20-\x7e]")


def _vis(item: bytes) -> str:
    """One string as words are compared: printable ASCII as is, any other byte as ``\\ooo``. ps
    itself keeps printable UTF-8 and writes some control bytes another way; such a word
    differs from ps's spelling but, like it, never equals a marker (``NAME=value`` in ASCII)."""
    if not _ESCAPED.search(item):
        return item.decode("ascii")
    return _ESCAPED.sub(lambda m: b"\\%03o" % m.group()[0], item).decode("ascii")

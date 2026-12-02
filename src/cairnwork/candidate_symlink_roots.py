"""Directories that a tracked symlink makes another name for an import root (#1996).

Each root is resolved the way the file system does (``realpath``): one segment at a time, a link
replaced by its target, ``..`` taken from the real parent. Only a link the root really passes
through can raise (an absolute or outside target, a target that grows without end, a target
that is not text); the caller then treats the configuration as "may name any directory". A
closed cycle is a path that names no directory, so it adds nothing."""

import hashlib
import unicodedata
from collections.abc import Iterable

from cairnwork.git_read_cap import read_git_bytes

_MAX_HOPS = 40  # the kernel stops at 32 (macOS) or 40 (Linux) links on one path
_MAX_TARGET = 4096  # a longer link target cannot be checked out
_MAX_PATH = 4096  # the whole path being resolved, in bytes, after any hop
_MAX_PARTS = 256  # and in segments: links cannot grow the path across hops without end


def _fold(name: str) -> str:
    return unicodedata.normalize("NFC", name).casefold()


def _read_targets(repo, oids: set[str]) -> dict[str, bytes]:
    """The text of every link blob, in one ``cat-file --batch`` call."""
    if not oids:
        return {}
    ordered = sorted(oids)
    raw = read_git_bytes(repo, "cat-file", "--batch", stdin=("\n".join(ordered) + "\n").encode())
    out: dict[str, bytes] = {}
    pos = 0
    for oid in ordered:
        end = raw.index(b"\n", pos)
        header = raw[pos:end].split(b" ")
        if len(header) != 3 or header[1] != b"blob":
            raise ValueError("unreadable symlink blob")
        size = int(header[2])
        if size > _MAX_TARGET:
            raise ValueError("symlink target too long")
        out[oid] = raw[end + 1 : end + 1 + size]
        pos = end + 1 + size + 1
    return out


def _link_table(repo, commit: str, entries: Iterable) -> dict[str, list[bytes]]:
    """Folded link path -> its targets (more than one only when names differ by case)."""
    found: list[tuple[str, str]] = []
    for item in read_git_bytes(repo, "ls-tree", "-r", "-z", commit).split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            if header.startswith(b"120000"):
                found.append(
                    (path.decode("utf-8", "surrogateescape"), header.split(b" ")[2].decode("ascii"))
                )
    found += [  # a link the candidate removes still aliased the root in the base
        (e.path, e.before_oid) for e in entries if e.before_mode == "120000" and e.before_oid
    ]
    blobs = _read_targets(repo, {oid for _, oid in found})
    table: dict[str, list[bytes]] = {}
    for name, oid in found:
        targets = table.setdefault(_fold(name), [])
        if blobs[oid] not in targets:
            targets.append(blobs[oid])
    return table


def _real(root: str, table: dict[str, list[bytes]]) -> str | None:
    """The real directory a root names; None when it leaves the repository before any link."""
    pending = [seg for seg in reversed(root.split("/"))]
    out: list[str] = []
    seen: set[bytes] = set()  # digests, so the memory does not grow with the path
    hops = 0
    while pending:
        seg = pending.pop()
        if seg in ("", "."):
            continue
        if seg == "..":
            if out:
                out.pop()
                continue
            if hops:
                raise ValueError("a symlink target leaves the repository")
            return None
        out.append(seg)
        targets = table.get(_fold("/".join(out)))
        if targets is None:
            continue
        hops += 1
        state = hashlib.blake2b(
            "/".join(out).encode() + b"\0" + "/".join(pending).encode()
        ).digest()
        if state in seen:
            return None  # a closed cycle names no directory
        seen.add(state)
        if hops > _MAX_HOPS or len(targets) != 1 or targets[0].startswith(b"/"):
            raise ValueError("symlink target cannot be resolved")
        out.pop()
        pending.extend(reversed(targets[0].decode("utf-8").split("/")))
        if (
            len(out) + len(pending) > _MAX_PARTS
            or sum(map(len, out)) + sum(map(len, pending)) > _MAX_PATH
        ):
            raise ValueError("the path grows too long")
    return _fold("/".join(out))


def with_symlink_aliases(
    repo, commit: str, roots: frozenset[str], entries: Iterable = ()
) -> frozenset[str]:
    """``roots`` plus the real directory of each root (``src`` counts as one) that passes through
    a tracked symlink. The set only grows; an unresolvable link on a root's path raises."""
    table = _link_table(repo, commit, entries)
    found = set(roots)
    if not table:
        return frozenset(found)
    for root in {*roots, "src"}:
        real = _real(root, table)
        if real is not None:
            found.add(real)
    return frozenset(found)

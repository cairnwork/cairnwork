from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import time
from importlib import metadata
from pathlib import Path

from cairnwork.failure_evidence import WINDOW as LOG_WINDOW

PATCH_LIMIT = 256 * 1024
CAP = 500 * 1024 * 1024
MIN_HIDDEN_LINE = 20
_ATTEMPT = re.compile(r"[A-Za-z0-9._-]{1,128}")
_NOFOLLOW = os.O_NOFOLLOW


def _check_attempt(attempt: object) -> str:
    if (
        not isinstance(attempt, str)
        or _ATTEMPT.fullmatch(attempt) is None
        or attempt in (".", "..")
    ):
        raise ValueError("unsafe attempt id")
    return attempt


def _no_link(path: Path) -> None:
    """Refuse a path component that is a symlink (lstat, never follows)."""
    try:
        mode = os.lstat(path).st_mode
    except FileNotFoundError:
        return
    if stat.S_ISLNK(mode) or not stat.S_ISDIR(mode):
        raise ValueError(f"not a plain directory: {path.name}")


def _private(path: Path, root: Path) -> None:
    """Create path (below root) as 0700 without following symlinks; chmod via the opened fd."""
    root = root.resolve()
    rel = path.relative_to(root)  # ValueError when outside the root
    cur = root
    for part in rel.parts:
        cur = cur / part
        _no_link(cur)
        if not cur.exists():
            os.mkdir(cur, 0o700)
    fd = os.open(cur, os.O_RDONLY | os.O_DIRECTORY | _NOFOLLOW)
    try:
        os.fchmod(fd, 0o700)
    finally:
        os.close(fd)


def _write_new(path: Path, data: bytes) -> None:
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)


def _hidden_lines(repo: str, base: str, test_commit: str) -> set[str] | None:
    """Long lines of the hidden test files; None (fail closed) when they cannot be read."""
    if not test_commit:
        return set()
    try:
        names = subprocess.run(
            ["git", "-C", repo, "diff", "--name-only", "-z", base, test_commit, "--"],
            capture_output=True,
            check=True,
        ).stdout.split(b"\0")
        lines: set[str] = set()
        for name in filter(None, names):
            blob = subprocess.run(
                ["git", "-C", repo, "show", b"%s:%s" % (test_commit.encode(), name)],
                capture_output=True,
                check=True,
            ).stdout
            for line in blob.decode("utf-8", "replace").splitlines():
                if len(line.strip()) >= MIN_HIDDEN_LINE:
                    lines.add(line.strip())
        return lines
    except (OSError, subprocess.SubprocessError):
        return None


def _overlaps(tail: bytes, hidden: set[str] | None) -> bool:
    if hidden is None:
        return True
    text = tail.decode("utf-8", "replace")
    return any(line in text for line in hidden)


def _record(data: dict) -> None:
    attempt = _check_attempt(data["attempt_id"])
    root = Path(data["state"])
    store = root.resolve() / "verified-retention"
    repo = data["repo"]
    patch = subprocess.run(
        ["git", "-C", repo, "format-patch", "--stdout", f"{data['base']}..{data['candidate']}"],
        capture_output=True,
        check=True,
    ).stdout
    tail = b""
    for name in data.get("logs", []):
        p = Path(name)
        if p.is_file():
            tail = p.read_bytes()[-LOG_WINDOW:]
    redact = _overlaps(tail, _hidden_lines(repo, data["base"], data.get("test_commit", "")))
    root.mkdir(parents=True, exist_ok=True)
    _private(store, root.resolve())
    item = store / attempt
    _private(item, store)
    if item.resolve().parent != store.resolve():
        raise ValueError("attempt path escapes the store")
    meta = {
        "attempt_id": attempt,
        "status": data["status"],
        "created": time.time(),
        "cairnwork_version": _cw_version(),
        "git_commit": data["candidate"],
        "python": sys.version,
        "pytest": _version(sys.executable, "pytest"),
        "sandbox_backend": _backend(),
        "test_commit": data.get("test_commit", ""),
        "patch_sha256": hashlib.sha256(patch).hexdigest(),
        "patch_size": len(patch),
        "log_tail_sha256": hashlib.sha256(tail).hexdigest(),
        "log_tail_size": len(tail),
        "redacted_hidden_overlap": redact,
    }
    _write_new(item / "record.json", json.dumps(meta).encode())
    if len(patch) <= PATCH_LIMIT:
        _write_new(item / "candidate.patch", patch)
    if not redact:
        _write_new(item / "verifier.log.tail", tail)
    _prune(store)


def _cw_version() -> str:
    try:
        return metadata.version("cairnwork")
    except Exception:  # noqa: BLE001 - metadata missing must not stop a diagnostic record
        return "unknown"


def _version(python: str, module: str) -> str:
    out = subprocess.run([python, "-m", module, "--version"], capture_output=True, text=True)
    return (out.stdout or out.stderr).strip()


def _backend() -> str:
    try:
        import cairnwork_sandbox

        backend = cairnwork_sandbox.select()
        return type(backend).__name__ if backend else "none"
    except (ImportError, OSError):
        return "unknown"


def _size(item: Path) -> int:
    total = 0
    for dirpath, _dirs, files in os.walk(item):
        for name in files:
            try:
                total += os.lstat(Path(dirpath) / name).st_size
            except OSError:
                continue
    return total


def _prune(store: Path, cap: int | None = None) -> None:
    limit = CAP if cap is None else cap
    now = time.time()
    items = []
    for item in store.iterdir():
        try:
            if stat.S_ISLNK(os.lstat(item).st_mode):
                continue  # never follow or delete through a link
            fd = os.open(item / "record.json", os.O_RDONLY | _NOFOLLOW)
            with os.fdopen(fd) as f:
                items.append((item, json.load(f)))
        except (OSError, ValueError):
            continue
    for item, meta in sorted(items, key=lambda pair: pair[1]["created"]):
        if not meta.get("extended") and now - meta["created"] > 14 * 86400:
            shutil.rmtree(item)
    items = [(p, m) for p, m in items if p.exists()]
    total = sum(_size(p) for p, _ in items)
    for item, _meta in sorted(items, key=lambda pair: pair[1]["created"]):
        if total <= limit:
            break
        size = _size(item)
        shutil.rmtree(item)
        total -= size


def _extend(root: Path, attempt: str) -> None:
    _check_attempt(attempt)
    store = root.resolve() / "verified-retention"
    item = store / attempt
    _no_link(store)
    _no_link(item)
    path = item / "record.json"
    try:
        fd = os.open(path, os.O_RDWR | _NOFOLLOW)
    except OSError as exc:  # ELOOP when record.json is a symlink
        raise ValueError("record.json is not a plain file") from exc
    with os.fdopen(fd, "r+") as f:
        data = json.load(f)
        data["extended"] = True
        f.seek(0)
        f.truncate()
        json.dump(data, f)
        os.fchmod(f.fileno(), 0o600)


def main() -> None:
    if sys.argv[1:] == ["record"]:
        _record(json.load(sys.stdin))
    elif len(sys.argv) == 4 and sys.argv[1] == "extend":
        _extend(Path(sys.argv[2]), sys.argv[3])


if __name__ == "__main__":
    main()

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

from cairnwork.failure_evidence import WINDOW as LOG_WINDOW

PATCH_LIMIT = 256 * 1024
CAP = 500 * 1024 * 1024


def _private(path: Path) -> None:
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)


def _record(data: dict) -> None:
    root = Path(data["state"])
    store = root / "verified-retention"
    _private(store)
    attempt = data["attempt_id"]
    if not attempt or any(
        c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in attempt
    ):
        return
    repo = data["repo"]
    patch = subprocess.run(
        ["git", "-C", repo, "format-patch", "--stdout", f"{data['base']}..{data['candidate']}"],
        capture_output=True,
        check=True,
    ).stdout
    item = store / attempt
    _private(item)
    meta = {
        "attempt_id": attempt,
        "status": data["status"],
        "created": time.time(),
        "cairnwork_version": "0.0.1.dev0",
        "git_commit": data["candidate"],
        "python": sys.version,
        "pytest": _version(sys.executable, "pytest"),
        "sandbox_backend": _backend(),
        "test_commit": data.get("test_commit", ""),
        "patch_sha256": hashlib.sha256(patch).hexdigest(),
        "patch_size": len(patch),
    }
    fd = os.open(item / "record.json", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(meta, f)
    if len(patch) <= PATCH_LIMIT:
        (item / "candidate.patch").write_bytes(patch)
        os.chmod(item / "candidate.patch", 0o600)
    tail = b""
    for name in data.get("logs", []):
        p = Path(name)
        if p.is_file():
            tail = p.read_bytes()[-LOG_WINDOW:]
    (item / "verifier.log.tail").write_bytes(tail)
    os.chmod(item / "verifier.log.tail", 0o600)
    _prune(store)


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


def _prune(store: Path) -> None:
    now = time.time()
    items = []
    for item in store.iterdir():
        try:
            meta = json.loads((item / "record.json").read_text())
            items.append((item, meta))
        except (OSError, ValueError):
            continue
    for item, meta in sorted(items, key=lambda pair: pair[1]["created"]):
        if not meta.get("extended") and now - meta["created"] > 14 * 86400:
            shutil.rmtree(item)
    items = [(p, m) for p, m in items if p.exists()]
    total = sum(f.stat().st_size for p, _ in items for f in p.rglob("*") if f.is_file())
    for item, _meta in sorted(items, key=lambda pair: pair[1]["created"]):
        if total <= CAP:
            break
        size = sum(f.stat().st_size for f in item.rglob("*") if f.is_file())
        shutil.rmtree(item)
        total -= size


def _extend(root: Path, attempt: str) -> None:
    path = root / "verified-retention" / attempt / "record.json"
    data = json.loads(path.read_text())
    data["extended"] = True
    path.write_text(json.dumps(data))
    os.chmod(path, 0o600)


def main() -> None:
    if sys.argv[1:] == ["record"]:
        _record(json.load(sys.stdin))
    elif len(sys.argv) == 4 and sys.argv[1] == "extend":
        _extend(Path(sys.argv[2]), sys.argv[3])


if __name__ == "__main__":
    main()

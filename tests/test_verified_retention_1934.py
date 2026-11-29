from __future__ import annotations

import json
import subprocess
import time

from experimental.verified_retention import __main__ as retention


def _repo(tmp_path, patch_size=3):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "a@b"], check=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "A"], check=True)
    (repo / "candidate.py").write_text("x" * patch_size)
    subprocess.run(["git", "-C", str(repo), "add", "candidate.py"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "base"], check=True)
    base = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()
    (repo / "candidate.py").write_text("y" * patch_size)
    subprocess.run(["git", "-C", str(repo), "commit", "-qam", "candidate"], check=True)
    candidate = subprocess.check_output(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], text=True
    ).strip()
    return repo, base, candidate


def _data(tmp_path, *, size=3, status="VERIFIED", log="safe verifier output", test_commit="a" * 40):
    repo, base, candidate = _repo(tmp_path, size)
    log_path = tmp_path / "verifier.log"
    log_path.write_text(log)
    return {
        "attempt_id": "attempt-1",
        "status": status,
        "repo": str(repo),
        "base": base,
        "candidate": candidate,
        "test_commit": test_commit,
        "logs": [str(log_path)],
        "state": str(tmp_path / "state"),
    }


def test_record_for_verified_and_failed_is_private_and_hash_only_for_hidden_tests(
    tmp_path, monkeypatch
):
    data = _data(tmp_path)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    monkeypatch.setattr(retention, "_backend", lambda: "seatbelt")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    record = json.loads((item / "record.json").read_text())
    assert record["status"] == "VERIFIED" and record["test_commit"] == "a" * 40
    assert "hidden" not in "".join(
        p.read_text(errors="ignore") for p in item.iterdir() if p.is_file()
    )
    assert (item / "candidate.patch").exists()
    assert item.stat().st_mode & 0o777 == 0o700
    assert (item / "record.json").stat().st_mode & 0o777 == 0o600


def test_large_patch_keeps_only_digest_and_failed_verdict(tmp_path, monkeypatch):
    data = _data(tmp_path, size=300_000, status="FAILED")
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    monkeypatch.setattr(retention, "_backend", lambda: "none")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    metadata = json.loads((item / "record.json").read_text())
    assert metadata["status"] == "FAILED" and metadata["patch_size"] > retention.PATCH_LIMIT
    assert metadata["patch_sha256"]
    assert not (item / "candidate.patch").exists()


def test_ttl_cap_prune_and_extension(tmp_path):
    store = tmp_path / "store"
    retention._private(store)
    for name, age, extended, size in (
        ("old", 20, False, 8),
        ("keep", 20, True, 8),
        ("new", 1, False, 8),
    ):
        item = store / name
        retention._private(item)
        (item / "blob").write_bytes(b"x" * size)
        (item / "record.json").write_text(
            json.dumps({"created": time.time() - age * 86400, "extended": extended})
        )
    retention._prune(store)
    assert not (store / "old").exists()
    assert (store / "keep").exists()
    assert (store / "new").exists()


def test_cleanup_hook_flag_off_does_not_spawn(monkeypatch, tmp_path):
    from cairnwork.verify_parts import remove_clone

    called = []
    monkeypatch.delenv("CAIRNWORK_EXPERIMENTAL_VERIFIED_RETENTION", raising=False)
    monkeypatch.setattr("cairnwork.verify_parts.subprocess.run", lambda *a, **k: called.append(a))

    class Result:
        attempt_id = "a"
        status = "FAILED"
        verified = False
        logs = []

    removed = []
    task = type("T", (), {"repo": tmp_path, "base_commit": "", "test_commit": ""})()
    remove_clone(lambda *_: removed.append(True), tmp_path, Result(), task=task, candidate="")
    assert removed == [True] and called == []

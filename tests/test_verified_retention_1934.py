from __future__ import annotations

import hashlib
import json
import subprocess
import time
from pathlib import Path

import pytest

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


def _plain(tmp_path, **kw):
    """Payload whose test commit is empty: no hidden tests, nothing to redact against."""
    return _data(tmp_path, test_commit="", **kw)


def test_record_for_verified_and_failed_is_private_and_hash_only_for_hidden_tests(
    tmp_path, monkeypatch
):
    data = _plain(tmp_path)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    monkeypatch.setattr(retention, "_backend", lambda: "seatbelt")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    record = json.loads((item / "record.json").read_text())
    assert record["status"] == "VERIFIED" and record["test_commit"] == ""
    assert "test_hidden" not in "".join(
        p.read_text(errors="ignore") for p in item.iterdir() if p.is_file()
    )
    assert (item / "candidate.patch").exists()
    assert item.stat().st_mode & 0o777 == 0o700
    assert (item / "record.json").stat().st_mode & 0o777 == 0o600


def test_large_patch_keeps_only_digest_and_failed_verdict(tmp_path, monkeypatch):
    data = _plain(tmp_path, size=300_000, status="FAILED")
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
    retention._private(store, tmp_path)
    for name, age, extended, size in (
        ("old", 20, False, 8),
        ("keep", 20, True, 8),
        ("new", 1, False, 8),
    ):
        item = store / name
        retention._private(item, tmp_path)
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


def _outside(tmp_path):
    out = tmp_path / "outside"
    out.mkdir()
    out.chmod(0o755)
    return out


def _mode(path):
    return path.stat().st_mode & 0o777


def test_store_dir_replaced_by_symlink_is_refused(tmp_path, monkeypatch):
    data = _plain(tmp_path)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    state = tmp_path / "state"
    state.mkdir()
    out = _outside(tmp_path)
    (state / "verified-retention").symlink_to(out)
    with pytest.raises(ValueError):
        retention._record(data)
    assert _mode(out) == 0o755 and list(out.iterdir()) == []


def test_item_dir_replaced_by_symlink_is_refused(tmp_path, monkeypatch):
    data = _plain(tmp_path)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    store = tmp_path / "state/verified-retention"
    store.mkdir(parents=True)
    out = _outside(tmp_path)
    (store / "attempt-1").symlink_to(out)
    with pytest.raises(ValueError):
        retention._record(data)
    assert _mode(out) == 0o755 and list(out.iterdir()) == []


def test_extend_refuses_record_json_symlink_and_leaves_target_alone(tmp_path):
    item = tmp_path / "state/verified-retention/attempt-1"
    item.mkdir(parents=True)
    target = tmp_path / "outside.json"
    target.write_text(json.dumps({"created": 1}))
    target.chmod(0o644)
    (item / "record.json").symlink_to(target)
    with pytest.raises(ValueError):
        retention._extend(tmp_path / "state", "attempt-1")
    assert _mode(target) == 0o644 and json.loads(target.read_text()) == {"created": 1}


@pytest.mark.parametrize(
    "bad", ["../x", "a/b", "/abs", ".", "..", "", "a" * 129, "a\n", "a b", "a\x00b", "é"]
)
def test_bad_attempt_ids_are_refused_by_record_and_extend(tmp_path, bad):
    data = _plain(tmp_path) | {"attempt_id": bad}
    with pytest.raises(ValueError):
        retention._record(data)
    with pytest.raises(ValueError):
        retention._extend(tmp_path / "state", bad)
    assert not (tmp_path / "x").exists()
    assert not (tmp_path / "state/verified-retention").exists()


def test_extend_marks_record_and_keeps_private_mode(tmp_path, monkeypatch):
    data = _plain(tmp_path, log="ok")
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    retention._record(data)
    retention._extend(tmp_path / "state", "attempt-1")
    path = tmp_path / "state/verified-retention/attempt-1/record.json"
    assert json.loads(path.read_text())["extended"] is True and _mode(path) == 0o600


def _with_hidden_tests(data, line):
    repo = data["repo"]
    Path(repo, "test_hidden.py").write_text(f"def test_h():\n    {line}\n    assert 1 == 1\n")
    subprocess.run(["git", "-C", repo, "add", "test_hidden.py"], check=True)
    subprocess.run(["git", "-C", repo, "commit", "-qm", "tests"], check=True)
    sha = subprocess.check_output(["git", "-C", repo, "rev-parse", "HEAD"], text=True).strip()
    return data | {"test_commit": sha}


SECRET = "assert secret_hidden_value(42) == 'expected-hidden-output'"


def test_log_tail_with_hidden_test_line_is_not_stored(tmp_path, monkeypatch):
    data = _with_hidden_tests(_plain(tmp_path, log=f"FAIL\n    {SECRET}\nE boom"), SECRET)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    meta = json.loads((item / "record.json").read_text())
    raw = Path(data["logs"][0]).read_bytes()
    assert meta["redacted_hidden_overlap"] is True
    assert meta["log_tail_sha256"] == hashlib.sha256(raw).hexdigest()
    assert meta["log_tail_size"] == len(raw)
    assert "expected-hidden-output" not in "".join(
        p.read_text(errors="ignore") for p in item.iterdir() if p.is_file()
    )
    assert not (item / "verifier.log.tail").exists()


def test_log_tail_without_overlap_is_kept_and_short_lines_do_not_count(tmp_path, monkeypatch):
    data = _with_hidden_tests(_plain(tmp_path, log="assert 1 == 1\nplain failure"), SECRET)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    meta = json.loads((item / "record.json").read_text())
    assert meta["redacted_hidden_overlap"] is False
    assert (item / "verifier.log.tail").read_text() == "assert 1 == 1\nplain failure"


def test_unreadable_hidden_tests_fail_closed(tmp_path, monkeypatch):
    data = _data(tmp_path, log="nothing secret here", test_commit="f" * 40)
    monkeypatch.setattr(retention, "_version", lambda *_: "pytest 8")
    retention._record(data)
    item = tmp_path / "state/verified-retention/attempt-1"
    assert json.loads((item / "record.json").read_text())["redacted_hidden_overlap"] is True
    assert not (item / "verifier.log.tail").exists()


def test_total_cap_evicts_oldest_first(tmp_path):
    store = tmp_path / "store"
    retention._private(store, tmp_path)
    for name, age in (("a", 2), ("b", 1), ("c", 0.5)):
        item = store / name
        retention._private(item, tmp_path)
        (item / "blob").write_bytes(b"x" * 50)
        (item / "record.json").write_text(json.dumps({"created": time.time() - age * 86400}))
    retention._prune(store, cap=100)
    assert [p.name for p in sorted(store.iterdir())] == ["c"]


def test_version_comes_from_package_metadata(monkeypatch):
    import importlib.metadata as md

    monkeypatch.setattr(md, "version", lambda _name: "9.9.9")
    assert retention._cw_version() == "9.9.9"

    def boom(_name):
        raise md.PackageNotFoundError

    monkeypatch.setattr(md, "version", boom)
    assert retention._cw_version() == "unknown"

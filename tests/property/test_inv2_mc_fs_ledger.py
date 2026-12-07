"""inv2-mc round 2: NC-021/031/039/040/053/055. Real tmp trees and repos; ESTALE races are
simulated by making the identity check see a different inode."""

import errno
import importlib.util
import itertools
import math
import os
import sqlite3
import stat

import pytest
from conftest import git

from cairnwork import bytecode_walk, grant_read, issue_runner, notary_migrate
from cairnwork import candidate_symlink_roots as csr
from cairnwork.intake_request import IntakeRefused
from cairnwork.issue_runner import IssueRefused
from cairnwork.ownership import InvalidOwnershipValue, OwnershipLedger, request_digest
from cairnwork.pipeline import TestCommitRejected


# NC-021 : grant_read ----------------------------------------------------------------------------
def mode(p):
    return stat.S_IMODE(os.lstat(p).st_mode)


def test_nc021_grant_opens_bits_and_never_follows_a_link(tmp_path):
    root = tmp_path / "r"
    (root / "d").mkdir(parents=True)
    (root / "d" / "f").write_text("x")
    (root / "d" / "f").chmod(0o600)
    (root / "d").chmod(0o700)
    outside = tmp_path / "secret"
    outside.write_text("s")
    outside.chmod(0o600)
    os.symlink(outside, root / "d" / "ln")
    grant_read.grant_read(root)
    assert mode(root / "d" / "f") & 0o044 == 0o044
    assert mode(root / "d") & 0o055 == 0o055
    assert mode(outside) == 0o600  # the link target outside the root is untouched


def test_nc021_replaced_entry_aborts(tmp_path, monkeypatch):
    root = tmp_path / "r"
    root.mkdir()
    (root / "f").write_text("x")
    calls = itertools.count()
    real = grant_read._ident
    monkeypatch.setattr(grant_read, "_ident", lambda st: (next(calls), real(st)))  # never equal
    with pytest.raises(OSError) as e:
        grant_read.grant_read(root)
    assert e.value.errno == errno.ESTALE


def test_nc021_root_that_is_a_symlink_is_refused(tmp_path):
    real = tmp_path / "real"
    real.mkdir()
    (tmp_path / "ln").symlink_to(real)
    with pytest.raises(OSError):
        grant_read.grant_read(tmp_path / "ln")


# NC-031 : test commit parent shape --------------------------------------------------------------
class Store:
    def __init__(self, parents=None, exc=None, has=True, required=False):
        self._p, self._e, self._has, self.required = parents, exc, has, required

    def has(self, _):
        return self._has

    def parent(self, *_):
        if self._e:
            raise self._e
        return self._p[0]  # pyright: ignore[reportOptionalSubscript]


class Gh:
    def __init__(self, parents=None, exc=None):
        self._p, self._e = parents, exc

    def parents(self, _):
        if self._e:
            raise self._e
        return self._p


A, B = "a" * 40, "b" * 40


def test_nc031_parent_shape_and_on_main(monkeypatch, tmp_path):
    seen = []
    monkeypatch.setattr(issue_runner, "require_on_main", lambda clone, sha, fetch: seen.append(sha))
    assert issue_runner._test_base(Gh([A]), tmp_path, B, Store(has=False)) == A  # pyright: ignore[reportArgumentType]
    assert issue_runner._test_base(Gh(), tmp_path, B, Store([A])) == A  # pyright: ignore[reportArgumentType]
    for parents in ([], [A, B], ["zz"], [A.upper()], [A + "0"]):  # 0, 2 parents, non-oid
        with pytest.raises(IssueRefused) as e:
            issue_runner._test_base(Gh(parents), tmp_path, B, Store(has=False))  # pyright: ignore[reportArgumentType]
        assert e.value.code == "TASK_TEST_COMMIT_SHAPE"
    assert seen == [A, A]  # shape-refused parents never reach the on-main check

    def not_on_main(clone, sha, fetch):
        raise RuntimeError("no")

    monkeypatch.setattr(issue_runner, "require_on_main", not_on_main)
    with pytest.raises(IssueRefused) as e:
        issue_runner._test_base(Gh([A]), tmp_path, B, Store(has=False))  # pyright: ignore[reportArgumentType]
    assert e.value.code == "TASK_TEST_BASE_NOT_ON_MAIN"
    with pytest.raises(IssueRefused) as e:
        issue_runner._test_base(Gh(exc=RuntimeError("HTTP 404")), tmp_path, B, Store(has=False))  # pyright: ignore[reportArgumentType]
    assert e.value.code == "TASK_TEST_COMMIT_UNKNOWN"
    with pytest.raises(RuntimeError, match="boom"):
        issue_runner._test_base(Gh(exc=RuntimeError("boom")), tmp_path, B, Store(has=False))  # pyright: ignore[reportArgumentType]
    with pytest.raises(IssueRefused) as e:
        issue_runner._test_base(
            Gh(),  # pyright: ignore[reportArgumentType]
            tmp_path,
            B,
            Store(exc=TestCommitRejected("TEST_STORE_UNSAFE", "x"), required=True),
        )
    assert e.value.code == "TASK_TEST_STORE_UNSAFE"


# NC-039 : notary migration probe ----------------------------------------------------------------
def test_nc039_probe_refuses_non_notary_and_wal_without_writing(tmp_path):
    junk = tmp_path / "junk.sqlite"
    junk.write_bytes(b"this is not sqlite" * 20)
    before = junk.read_bytes()
    with pytest.raises(IntakeRefused):
        notary_migrate.refuse_unmigrated(junk)
    assert junk.read_bytes() == before and sorted(p.name for p in tmp_path.iterdir()) == [
        "junk.sqlite"
    ]
    wal = tmp_path / "wal.sqlite"
    c = sqlite3.connect(wal)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("create table t(x)")
    c.commit()
    c.close()
    with pytest.raises(IntakeRefused) as e:
        notary_migrate.refuse_unmigrated(wal)
    assert e.value.code
    (tmp_path / "d").mkdir()
    with pytest.raises(IntakeRefused) as e2:
        notary_migrate.refuse_unmigrated(tmp_path / "d")
    assert e2.value.code == "BAD_STATE"
    notary_migrate.refuse_unmigrated(tmp_path / "absent")  # no notary yet: nothing to refuse
    empty = tmp_path / "empty.sqlite"
    empty.write_bytes(b"")
    notary_migrate.refuse_unmigrated(empty)  # blank database: the run creates it


# NC-040 : ownership value validation ------------------------------------------------------------
def test_nc040_values_validated_before_any_write(tmp_path):
    led = OwnershipLedger(tmp_path / "o.sqlite")
    ok = {"a": [1, "x", None, True, 1.5]}
    led.bind("k1", ok, "nexus-new", "c1")
    bad_requests = [
        {1: "x"},
        {"a": {1, 2}},
        {"a": float("nan")},
        {"a": math.inf},
        {"a": b"x"},
        {"a": (1, 2)},
        {"a": object()},
        [1],
        "s",
        None,
    ]
    for req in bad_requests:
        with pytest.raises(InvalidOwnershipValue):
            led.bind("k2", req, "nexus-new", "c2")
    for key, card in [
        ("", "c"),
        (" k", "c"),
        ("k ", "c"),
        (5, "c"),
        ("k", ""),
        ("k", "c "),
        ("k", None),
    ]:
        with pytest.raises(InvalidOwnershipValue):
            led.bind(key, ok, "nexus-new", card)
    with pytest.raises(InvalidOwnershipValue):
        led.bind("k3", ok, "someone-else", "c3")
    with pytest.raises(InvalidOwnershipValue):
        led.get()
    with pytest.raises(InvalidOwnershipValue):
        led.get(task_id="x", idempotency_key="y")
    c = sqlite3.connect(tmp_path / "o.sqlite")
    assert c.execute("select count(*) from task_ownership").fetchone()[0] == 1  # nothing half-bound
    assert request_digest({"b": 1, "a": 2}) == request_digest({"a": 2, "b": 1})


# NC-053 : bytecode_walk -------------------------------------------------------------------------
def test_nc053_opened_classifies_and_fails_closed(tmp_path, monkeypatch):
    d = tmp_path / "d"
    d.mkdir()
    (d / "plain.txt").write_text("hi")
    (d / "disguised.dat").write_bytes(importlib.util.MAGIC_NUMBER + b"\0\0")
    (d / "sub").mkdir()
    (d / "ln").symlink_to(d / "sub")
    _, found = bytecode_walk.opened(str(d))
    kinds = {n: k for n, k, _i, _e in found}
    assert kinds == {"plain.txt": "other", "disguised.dat": "bytecode", "sub": "dir", "ln": "link"}
    (tmp_path / "f").write_text("x")
    with pytest.raises(NotADirectoryError):
        bytecode_walk.opened(str(tmp_path / "f"))
    (tmp_path / "l2").symlink_to(d)
    with pytest.raises(NotADirectoryError):  # a symlinked root is never walked
        bytecode_walk.opened(str(tmp_path / "l2"))
    calls = itertools.count()
    monkeypatch.setattr(bytecode_walk, "ident", lambda st: next(calls))  # replaced while listed
    with pytest.raises(OSError) as e:
        bytecode_walk.opened(str(d))
    assert e.value.errno == errno.ESTALE


def test_nc053_unreadable_hardlinked_file_is_an_error_row_not_clean(tmp_path):
    d = tmp_path / "d"
    d.mkdir()
    f = d / "a"
    f.write_bytes(importlib.util.MAGIC_NUMBER)
    os.link(f, d / "b")
    f.chmod(0)
    try:
        _, found = bytecode_walk.opened(str(d))
    finally:
        f.chmod(0o600)
    rows = {n: (k, err) for n, k, _i, err in found}
    for name in ("a", "b"):  # nlink>1 mode is not ours to change: error row, never "other"
        assert rows[name][0] == "other" and rows[name][1], rows


# NC-055 : candidate_symlink_roots ---------------------------------------------------------------
def real(root, table):
    return csr._real(
        root,
        {
            csr._fold(k): [v.encode() if isinstance(v, str) else v for v in vs]
            for k, vs in table.items()
        },
    )


def test_nc055_real_resolution_and_refusals():
    assert real("lib", {"lib": ["src/impl"]}) == "src/impl"
    assert real("../x", {"lib": ["y"]}) is None  # leaves the repo before any link: no alias
    for table in ({"a": ["../x"]}, {"a": ["x/../../.."]}):  # a link target escaping the repo
        with pytest.raises(ValueError, match="leaves the repository"):
            real("a/b", table)
    with pytest.raises(ValueError, match="cannot be resolved"):
        real("a", {"a": ["/abs"]})
    with pytest.raises(ValueError, match="cannot be resolved"):
        real("a", {"a": ["x", "y"]})  # two spellings: ambiguous
    assert real("a", {"a": ["a"]}) is None  # a closed cycle names no directory
    chain = {f"l{i}": [f"l{i + 1}"] for i in range(200)}
    with pytest.raises(ValueError):
        real("l0", chain)
    with pytest.raises(ValueError, match="too long"):
        real("a", {"a": ["x" * 5000]})


def test_nc055_aliases_on_a_real_repo_only_grow(tmp_path):
    r = tmp_path / "r"
    r.mkdir()
    git(r, "init", "-q", "-b", "main", "--template=")
    git(r, "config", "user.email", "t@example.invalid")
    git(r, "config", "user.name", "t")
    (r / "real").mkdir()
    (r / "real" / "t.py").write_text("x\n")
    os.symlink("real", r / "alias")
    git(r, "add", "-A")
    git(r, "commit", "-q", "-m", "b")
    head = git(r, "rev-parse", "HEAD")
    assert csr.with_symlink_aliases(r, head, frozenset({"alias"})) >= {"alias", "real"}
    plain = frozenset({"tests"})
    assert csr.with_symlink_aliases(r, head, plain) >= plain

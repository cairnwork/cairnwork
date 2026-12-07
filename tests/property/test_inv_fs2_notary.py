# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
# Sources: CC-015 notary.py:250-286; CC-016 notary.py:279-281; FS-021 src/cairnwork/notary.py:250-283; FS-022 notary_verify.py:181-202; FS-023 notary_verify.py:133-154.
"""Notary invariants: concurrent notarize records one row; rows are request-bound; Core faults
never verify. Search for counterexamples only (NO_CEX_FOUND / COUNTEREXAMPLE)."""

from __future__ import annotations

import random
import sqlite3
import threading
import time

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from product.adapters.generic_verification import verify_generic_changeset
from test_inv_fs0_common import tmpdir

from cairnwork.notary import AttemptRequestMismatch, Notary
from cairnwork.notary_verify import _columns_match, call_core
from tests.test_notary import FAIL, PASS, change, spec


def _notarize(notary, repo, base, head, obs=PASS, s=None):
    return notary.notarize("task-1", "a1", s or spec(), repo, base, head, obs)


def _rows(db):
    conn = sqlite3.connect(db)
    try:
        return conn.execute(
            "SELECT status, response_json, request_hash FROM core_verifications"
        ).fetchall()
    finally:
        conn.close()


def _key(verdict):
    return (
        verdict.status,
        verdict.integrity,
        verdict.http_status,
        verdict.candidate_commit,
        verdict.request_hash,
    )


@pytest.fixture
def committed(repo):
    base, head = change(repo, {"src/a.py": "x = 2\n"})
    return repo, base, head


@settings(max_examples=6)
@given(seed=st.integers(0, 2**31), threads=st.integers(2, 6))
def test_cc_015_concurrent_notarize_records_one_row_and_one_verdict(committed, seed, threads):
    """CC-015: concurrent notarize of one (task, attempt) leaves one DB row and every caller gets
    the same verdict, even when Core answers differently (VERIFIED vs fault); notary.py:250-286."""
    repo, base, head = committed
    errors, results = [], []
    with tmpdir() as root:
        barrier = threading.Barrier(threads, timeout=20)

        def core(request):
            rng = random.Random(seed + threading.get_ident())
            time.sleep(rng.random() * 0.02)
            if rng.random() < 0.5:
                raise RuntimeError("Core exploded")
            return verify_generic_changeset(request)

        notary = Notary(root / "n.sqlite", core_verify=core)

        def worker():
            try:
                barrier.wait()
                results.append(_key(_notarize(notary, repo, base, head)))
            except BaseException as exc:  # noqa: BLE001
                errors.append(repr(exc))

        pool = [threading.Thread(target=worker, daemon=True) for _ in range(threads)]
        for t in pool:
            t.start()
        for t in pool:
            t.join(timeout=60)
        assert not any(t.is_alive() for t in pool)
        assert not errors, errors
        assert len(_rows(root / "n.sqlite")) == 1
    assert len(results) == threads and len(set(results)) == 1


def test_cc_016_first_recorded_row_wins_the_insert_race(committed):
    """CC-016: when another call records the attempt while this one waits for Core, the later
    INSERT is dropped and the earlier verdict is returned; notary.py:279-281."""
    repo, base, head = committed
    with tmpdir() as root:
        db = root / "n.sqlite"
        first = Notary(db)  # real Core: VERIFIED
        calls = {"n": 0}

        def late_core(request):
            calls["n"] += 1
            winner = _notarize(first, repo, base, head)  # records the row meanwhile
            assert winner.verified
            raise RuntimeError("late Core fault")

        second = Notary(db, core_verify=late_core)
        verdict = _notarize(second, repo, base, head)
        assert calls["n"] == 1
        assert verdict.verified, "the later (fault) outcome overwrote the earlier row"
        rows = _rows(db)
        assert len(rows) == 1 and rows[0][0] == "VERIFIED"


@settings(max_examples=12)
@given(variant=st.sampled_from(["obs_fail", "spec_paths", "spec_deletions", "spec_verifier"]))
def test_fs_021_changed_request_never_returns_the_old_verdict(committed, variant):
    """FS-021: a recorded row is bound to its request hash: renotarizing the same attempt with a
    changed request raises AttemptRequestMismatch, never the old verdict; notary.py:250-283,383-389."""
    repo, base, head = committed
    with tmpdir() as root:
        notary = Notary(root / "n.sqlite")
        assert _notarize(notary, repo, base, head).verified
        altered = {
            "obs_fail": dict(obs=FAIL),
            "spec_paths": dict(s=spec(allowed=("src/a.py", "src/b.py"))),
            "spec_deletions": dict(s=spec(deletions=True)),
            "spec_verifier": dict(s=spec(verifiers=("pytest", "ruff"))),
        }[variant]
        with pytest.raises(AttemptRequestMismatch):
            _notarize(notary, repo, base, head, **altered)


@given(field=st.sampled_from(["task", "attempt", "base", "head", "executed_tree"]))
def test_fs_021b_request_change_cannot_match_old_row(field):
    """FS-021: changing any request-binding column cannot match the previously recorded verdict; notary_verify.py:133-154."""
    base, head, task, attempt = "a" * 40, "b" * 40, "task", "attempt"
    request = {
        "acceptance_contract": {"contract_id": task},
        "change_set": {
            "change_set_id": f"{task}/{attempt}",
            "source_revision": f"git-commit:{base}",
            "target_revision": f"git-commit:{head}",
        },
    }
    assert _columns_match(request, task, attempt, base, head)
    altered = {
        "acceptance_contract": dict(request["acceptance_contract"]),
        "change_set": dict(request["change_set"]),
    }
    if field == "task":
        altered["acceptance_contract"]["contract_id"] = "other"
    elif field == "attempt":
        altered["change_set"]["change_set_id"] = "task/other"
    elif field == "base":
        altered["change_set"]["source_revision"] = "git-commit:" + "c" * 40
    else:  # head and executed_tree both change the target revision
        altered["change_set"]["target_revision"] = "git-commit:" + "c" * 40
    assert not _columns_match(altered, task, attempt, base, head)


_REPLIES = st.one_of(
    st.none(),
    st.integers(),
    st.text(max_size=5),
    st.lists(st.integers(), max_size=2),
    st.dictionaries(st.text(max_size=3), st.integers(), max_size=2),
    st.just(float("nan")),
    st.just(float("inf")),
    st.just(object()),
)


@given(
    status=st.one_of(
        st.integers(-5, 600), st.booleans(), st.floats(), st.none(), st.text(max_size=3)
    ),
    reply=_REPLIES,
)
def test_fs_022_malformed_core_responses_fail_closed(status, reply):
    """FS-022: a malformed/non-int/zero status or non-dict reply is never recorded as a normal
    Core answer: status 0 plus an error record; a clean int status with a dict reply passes
    through; notary_verify.py:181-202."""
    got_status, response = call_core(lambda _: (status, reply), {})
    clean = type(status) is int and status != 0 and isinstance(reply, dict) and _serialisable(reply)
    if clean:
        assert got_status == status and response == reply
    else:
        assert got_status == 0 and isinstance(response, dict) and "error" in response


def _serialisable(value):
    import json

    try:
        json.dumps(value, allow_nan=False)
        return True
    except (TypeError, ValueError):
        return False


@settings(max_examples=10)
@given(kind=st.sampled_from(["raise", "none", "zero", "bool", "str_reply", "nan_reply"]))
def test_fs_022b_end_to_end_bad_core_is_never_verified(committed, kind):
    """FS-022: through Notary.notarize, any broken Core behaviour records an unverified verdict;
    notary_verify.py:181-202."""
    repo, base, head = committed

    def core(_request):
        if kind == "raise":
            raise ConnectionError("down")
        return {
            "none": (200, None),
            "zero": (0, {}),
            "bool": (True, {"status": "VERIFIED"}),
            "str_reply": (200, "VERIFIED"),
            "nan_reply": (200, {"x": float("nan")}),
        }[kind]

    with tmpdir() as root:
        verdict = _notarize(Notary(root / "n.sqlite", core_verify=core), repo, base, head)
        assert not verdict.verified


@given(field=st.sampled_from(["task", "attempt", "base", "head"]))
def test_fs_023_row_key_commit_and_binding_hash_are_checked(field):
    """FS-023: row keys and commit columns must match the request; notary_verify.py:133-154."""
    base, head, task, attempt = "a" * 40, "b" * 40, "task", "attempt"
    request = {
        "acceptance_contract": {"contract_id": task},
        "change_set": {
            "change_set_id": f"{task}/{attempt}",
            "source_revision": f"git-commit:{base}",
            "target_revision": f"git-commit:{head}",
        },
    }
    assert _columns_match(request, task, attempt, base, head)
    args = {
        "task": ("else", attempt, base, head),
        "attempt": (task, "else", base, head),
        "base": (task, attempt, "c" * 40, head),
        "head": (task, attempt, base, "c" * 40),
    }[field]
    assert not _columns_match(request, *args)


@given(binding=st.sampled_from(["wrong_hash", "wrong_head", "not_dict"]))
def test_fs_023b_binding_must_match_hash_and_names(binding):
    """FS-023: with a binding, the contract's requirements_hash and the binding's base/head
    must agree; any mismatch is not a match; notary_verify.py:133-154."""
    base, head, task, attempt, tree = "a" * 40, "b" * 40, "task", "attempt", "d" * 40
    good = {"base": base, "head": head, "executed_tree": tree}
    from cairnwork.notary_verify import binding_hash

    request = {
        "acceptance_contract": {"contract_id": task, "requirements_hash": binding_hash(good)},
        "change_set": {
            "change_set_id": f"{task}/{attempt}",
            "source_revision": f"git-commit:{base}",
            "target_revision": f"git-tree:{tree}",
        },
    }
    assert _columns_match(request, task, attempt, base, head, good)
    bad = {
        "wrong_hash": {**good, "executed_tree": "e" * 40},
        "wrong_head": {**good, "head": "c" * 40},
        "not_dict": "x",
    }[binding]
    assert not _columns_match(request, task, attempt, base, head, bad)

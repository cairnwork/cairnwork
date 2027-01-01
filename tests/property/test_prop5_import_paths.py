"""import_paths change what the verifiers import, so they are part of the request digest and of a
receipt's binding (bug commit c3b9b303a6)."""

from __future__ import annotations

import base64
import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork.ownership import request_digest
from cairnwork.pipeline import TaskSpec
from cairnwork_attest.bundle import read_bundle
from cairnwork_attest.verify import verify_bundle
from tests.attest.binding_helpers import notarize_bound, producer, receiver, resign, sign_bound

PROP = settings(max_examples=25, deadline=None, derandomize=True)
paths = st.lists(st.sampled_from(["src", "lib", "a", "b/c", "vendor"]), max_size=3, unique=True)


def _digest(import_paths: list[str]) -> str:
    spec = TaskSpec(
        idempotency_key="k", card_hash="c", title="t", instructions="i", repo=Path("/r"),
        base_commit="0" * 40, allowed_files=("src/a.py",), verifiers=(("pytest", ("pytest",)),),
        import_paths=tuple(import_paths),
    )  # fmt: skip
    return request_digest(spec.request())


@PROP
@given(first=paths, second=paths)
def test_the_request_digest_differs_exactly_when_the_import_paths_do(first, second):
    assert (_digest(first) != _digest(second)) == (first != second)


@pytest.fixture(scope="module")
def world(tmp_path_factory):
    root = tmp_path_factory.mktemp("imports")
    p = producer(root)
    state = root / "state"
    run = notarize_bound(state, p, import_paths=("src", "lib"))
    bundle = sign_bound(state, run, root / "bundle.json")
    full = receiver(root, "full", p["work"], p["head"], p["tests"])
    return {"root": root, "state": state, "bundle": bundle, "full": full, "head": p["head"]}


def _verify(world, bundle):
    return verify_bundle(
        bundle, public_key_pem=world["state"] / "public.pem", repo=world["full"],
        expected_candidate=world["head"],
    )  # fmt: skip


@PROP
@given(other=paths.filter(lambda v: v != ["src", "lib"]))
def test_a_receipt_with_swapped_import_paths_is_refused(world, other):
    """The receiver side of the same binding (main-only value: the parent has no such key)."""
    assert _verify(world, world["bundle"]).ok
    stmt = json.loads(base64.b64decode(read_bundle(world["bundle"])["payload"]))
    if other:
        stmt["predicate"]["binding"]["import_paths"] = other
    else:
        del stmt["predicate"]["binding"]["import_paths"]
    (world["root"] / "edited.json").unlink(missing_ok=True)
    out = _verify(world, resign(world["state"], stmt, world["root"] / "edited.json"))
    assert out.code == "BINDING_HASH_MISMATCH", out

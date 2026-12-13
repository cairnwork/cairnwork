"""INV-B06..B13: the Core wire protocol's canonical JSON and hashes (cairnwork_protocol).

Implicit rules: a hash binds the *content*, not the spelling. Key order, list order of the fields
the protocol sorts, and the Python container type must not change a hash; any change of content
must. The verifier and Core compute these independently and compare them byte for byte.
"""

from __future__ import annotations

import json
import random
from typing import Any

import pytest
from _invb_common import pick
from hypothesis import assume, given
from hypothesis import strategies as st

from cairnwork_protocol import (
    acceptance_contract_hash,
    canonical_hash,
    canonical_json,
    change_manifest_hash,
    change_set_hash,
    evidence_bundle_hash,
    verification_plan_hash,
)

_TEXT = st.text(max_size=6)  # includes lone surrogates and non-ASCII on purpose
_LEAF = st.one_of(st.none(), st.booleans(), st.integers(-(10**20), 10**20), _TEXT)
_JSON = st.recursive(
    _LEAF,
    lambda c: st.one_of(st.lists(c, max_size=3), st.dictionaries(_TEXT, c, max_size=3)),
    max_leaves=8,
)


def _same(a, b) -> bool:
    """Strict structural equality: 1 is not True, a tuple counts as a list."""
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b, strict=True))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def _shuffled_dict(value: Any, rng: random.Random) -> Any:
    if isinstance(value, dict):
        items = [(k, _shuffled_dict(v, rng)) for k, v in value.items()]
        rng.shuffle(items)
        return dict(items)
    if isinstance(value, list):
        return [_shuffled_dict(v, rng) for v in value]
    return value


@pick()
@given(_JSON)
def test_invb06_canonical_json_is_ascii_and_reads_back_to_the_same_value(value):
    text = canonical_json(value)
    assert text.isascii()
    assert _same(json.loads(text), value)
    assert canonical_json(json.loads(text)) == text  # idempotent


@pick()
@given(_JSON, st.integers(0, 2**16))
def test_invb07_canonical_json_ignores_key_order_and_container_type(value, seed):
    assert canonical_json(_shuffled_dict(value, random.Random(seed))) == canonical_json(value)


@pick()
@given(_JSON, _JSON)
def test_invb08_equal_hash_means_equal_value(a, b):
    """The hash separates values the JSON text separates (no 1/True/"1" or key/value mix-up)."""
    assert (canonical_hash(a) == canonical_hash(b)) == _same(a, b)


@pick()
@given(st.sampled_from([1.5, float("nan"), float("inf"), b"x", {1, 2}, object()]))
def test_invb09_canonical_json_refuses_non_json_values(bad):
    for value in (bad, [bad], {"k": bad}):
        with pytest.raises(TypeError):
            canonical_json(value)
    with pytest.raises(TypeError):
        canonical_json({1: "int key"})


_OID = st.one_of(st.none(), st.text(alphabet="0123456789abcdef", min_size=40, max_size=40))
_MODE = st.sampled_from([None, "100644", "100755", "120000"])
_ENTRY = st.fixed_dictionaries(
    {
        "path": st.text(alphabet="abc/._", min_size=1, max_size=5),
        "change_type": st.sampled_from(["A", "M", "D", "T"]),
        "before_oid": _OID,
        "after_oid": _OID,
        "before_mode": _MODE,
        "after_mode": _MODE,
    }
)
_MANIFEST = st.fixed_dictionaries(
    {
        "source_tree": st.text(alphabet="abc:0123", min_size=1, max_size=8),
        "target_tree": st.text(alphabet="abc:0123", min_size=1, max_size=8),
        "entries": st.lists(_ENTRY, max_size=4, unique_by=lambda e: e["path"]),
    }
)


@pick()
@given(_MANIFEST, st.integers(0, 2**16))
def test_invb10_manifest_hash_ignores_entry_and_key_order(manifest, seed):
    rng = random.Random(seed)
    other = _shuffled_dict(manifest, rng)
    rng.shuffle(other["entries"])
    assert change_manifest_hash(other) == change_manifest_hash(manifest)


@pick()
@given(_MANIFEST, st.data())
def test_invb11_manifest_hash_changes_with_any_field(manifest, data):
    """Changing the source/target tree or any one field of any entry changes the hash."""
    base = change_manifest_hash(manifest)
    top = data.draw(st.sampled_from(["source_tree", "target_tree"]))
    changed = {**manifest, top: manifest[top] + "x"}
    assert change_manifest_hash(changed) != base
    assume(manifest["entries"])
    index = data.draw(st.integers(0, len(manifest["entries"]) - 1))
    field = data.draw(st.sampled_from(list(manifest["entries"][0])))
    entry = dict(manifest["entries"][index])
    old = entry[field]
    entry[field] = (old or "") + "z" if field != "change_type" else old + "z"
    entries = list(manifest["entries"])
    entries[index] = entry
    assert change_manifest_hash({**manifest, "entries": entries}) != base


_NAMES = st.lists(st.text(alphabet="abc/.", min_size=1, max_size=4), max_size=4, unique=True)
_IDS = st.lists(
    st.text(alphabet="abcxyz", min_size=1, max_size=4), min_size=1, max_size=4, unique=True
)


@pick()
@given(_NAMES, _NAMES, _IDS, st.integers(0, 2**16))
def test_invb12_set_valued_fields_are_order_independent_and_bound(paths, deleted, ids, seed):
    rng = random.Random(seed)

    def shuffled(items):
        items = list(items)
        rng.shuffle(items)
        return items

    cs = {
        "change_set_id": "c/1",
        "source_revision": "git-commit:a",
        "target_revision": "git-commit:b",
        "diff_hash": "sha256:0",
        "paths": paths,
        "deleted_paths": deleted,
    }
    assert change_set_hash(
        {**cs, "paths": shuffled(paths), "deleted_paths": shuffled(deleted)}
    ) == (change_set_hash(cs))
    assert change_set_hash({**cs, "change_set_id": "c/2"}) != change_set_hash(cs)
    assert change_set_hash({**cs, "paths": [*paths, "extra"]}) != change_set_hash(cs)
    assert change_set_hash({**cs, "deleted_paths": [*deleted, "extra"]}) != change_set_hash(cs)

    contract = {
        "contract_id": "k",
        "requirements_hash": "sha256:1",
        "required_verifier_ids": ids,
        "allowed_paths": paths,
        "deletion_policy": "FORBID",
    }
    shuf = {**contract, "required_verifier_ids": shuffled(ids), "allowed_paths": shuffled(paths)}
    assert acceptance_contract_hash(shuf) == acceptance_contract_hash(contract)
    assert acceptance_contract_hash({**contract, "deletion_policy": "ALLOW"}) != (
        acceptance_contract_hash(contract)
    )
    plan = {
        "plan_id": "p",
        "acceptance_contract_hash": "sha256:1",
        "change_set_hash": "sha256:2",
        "required_verifier_ids": ids,
    }
    assert verification_plan_hash({**plan, "required_verifier_ids": shuffled(ids)}) == (
        verification_plan_hash(plan)
    )
    assert verification_plan_hash({**plan, "required_verifier_ids": [*ids, "more"]}) != (
        verification_plan_hash(plan)
    )


_OBS = st.fixed_dictionaries(
    {
        "verifier_id": st.text(alphabet="vw", min_size=1, max_size=2),
        "artifact_id": st.text(alphabet="ab", min_size=1, max_size=2),
        "artifact_hash": st.sampled_from(["sha256:1", "sha256:2"]),
        "status": st.sampled_from(["PASS", "FAIL"]),
    }
)


def _bundle(observations):
    return {
        "bundle_id": "b",
        "acceptance_contract_hash": "sha256:1",
        "change_set_hash": "sha256:2",
        "verification_plan_hash": "sha256:3",
        "observations": observations,
    }


@pick()
@given(
    st.lists(_OBS, max_size=4, unique_by=lambda o: (o["verifier_id"], o["artifact_id"])),
    st.integers(0, 2**16),
)
def test_invb13_bundle_hash_ignores_observation_order_when_keys_are_distinct(obs, seed):
    shuffled = list(obs)
    random.Random(seed).shuffle(shuffled)
    assert evidence_bundle_hash(_bundle(shuffled)) == evidence_bundle_hash(_bundle(obs))

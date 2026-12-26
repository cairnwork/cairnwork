"""Property: an attestation whose ids or tree Core or the notary would not accept is refused.

Sources: 2ae2edcdd9 (#445, required_verifier_ids), 265f8318eb (#232, notary overlay check).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from prop6_common import PROP, scratch

from cairnwork.notary import NotaryInputError

# what nexus-core's _require_ids refuses, built from the one id the fixture observes
_SPACE = st.sampled_from([" ", "\t", "\n", "  "])
_BAD_IDS = st.one_of(
    st.integers(min_value=2, max_value=4).map(lambda n: ["pytest"] * n),
    st.just([]),
    _SPACE.map(lambda s: [s + "pytest"]),
    _SPACE.map(lambda s: ["pytest" + s]),
    st.sampled_from([["pytest\x00"], [""]]),
)


@PROP
@given(ids=_BAD_IDS)
def test_required_ids_core_refuses_never_verify(ids):
    from tests.attest.test_receipt_consistency import _chained, _v01

    def edit(predicate):
        for part in ("acceptance_contract", "verification_plan"):
            predicate["request"][part]["required_verifier_ids"] = list(ids)
        _chained(predicate["request"])

    with scratch() as repo, tempfile.TemporaryDirectory() as tmp:
        out = _v01(Path(tmp), repo, edit)
    assert out.code == "RECEIPT_INCONSISTENT", out


@PROP
@given(wrong=st.sampled_from(["head_tree", "wrong_parent"]))
def test_the_notary_refuses_an_executed_tree_that_is_not_head_under_the_tests(wrong):
    from tests.attest.binding_helpers import TESTS, executed, git, notarize_bound, producer

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        p = producer(root)
        work = p["work"]
        if wrong == "wrong_parent":
            tree, _ = executed(work, p["head"], p["tests"], tuple(sorted(TESTS)))
            parent = p["base"]
        else:
            tree = git(work, "rev-parse", f"{p['head']}^{{tree}}")
            parent = p["head"]
        judged = git(work, "commit-tree", tree, "-p", parent, "-m", "judged")
        with pytest.raises(NotaryInputError):
            notarize_bound(root / "state", p, tree_and_judged=(tree, judged), unchecked=False)

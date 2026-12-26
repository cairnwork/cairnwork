"""Property: an attestation whose ids or tree Core or the notary would not accept is refused.

Sources: 2ae2edcdd9 (#445, required_verifier_ids), 265f8318eb (#232, notary overlay check).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st
from prop6_common import NAMES, PROP, scratch

from cairnwork.notary import NotaryInputError

# what nexus-core's _require_ids refuses, built from the one id the fixture observes
_BAD_IDS = {
    "none": [],
    "empty": [""],
    "nul": ["pytest\x00"],
    "twice": ["pytest", "pytest"],
    "four_times": ["pytest"] * 4,
    "space_before": [" pytest"],
    "space_after": ["pytest "],
    "tab_before": ["\tpytest"],
    "tab_after": ["pytest\t"],
    "newline_before": ["\npytest"],
    "newline_after": ["pytest\n"],
}


@pytest.mark.parametrize("ids", list(_BAD_IDS.values()), ids=list(_BAD_IDS))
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
@given(extra=st.one_of(st.none(), NAMES))
def test_the_notary_refuses_an_executed_tree_that_is_not_head_under_the_tests(extra):
    from tests.attest.binding_helpers import git, notarize_bound, producer

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        p = producer(root)
        work = p["work"]
        # head's own tree (no tests laid over it), or that plus a file nobody committed as a test
        if extra is not None:
            git(work, "read-tree", p["head"])
            blob = git(work, "rev-parse", f"{p['head']}:src/a.py")
            git(work, "update-index", "--add", "--cacheinfo", f"100644,{blob},src/{extra}.py")
            tree = git(work, "write-tree")
        else:
            tree = git(work, "rev-parse", f"{p['head']}^{{tree}}")
        judged = git(work, "commit-tree", tree, "-p", p["head"], "-m", "judged")
        with pytest.raises(NotaryInputError, match="executed_tree"):
            notarize_bound(root / "state", p, tree_and_judged=(tree, judged), unchecked=False)

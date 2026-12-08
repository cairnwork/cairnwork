"""F05 — 綁定／回執／tamper 掃描涵蓋 PRIORITY。

通用規則：語意等價的不同寫法（別名、with/loop/unpack、pytest_plugins 綁定）都被同一掃描規則抓到；回執只認綁定欄位完整一致者。
來源：9cfc9ffd22 (#1693, #587, #1682); 4ed32fcff6 (#1676, #587); d34b6a20a2 (#1640, #1039); 9e84b3fe1f (#1599, #449); fa9ccab227 (#1590, #612)。
"""
# ruff: noqa: E501  (來源 commit 清單與長斷言說明)

from __future__ import annotations

import ast
import importlib
import keyword
import os
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or its ``attr``); only a target absent from this revision may be skipped.

    Any other ImportError (a real import regression, even inside an existing module) propagates.
    Strict by default: an absent target fails, so CI cannot go green by skipping. Only
    PROP_PARENT_MODE=1 (the gate replaying an old parent commit) turns "absent" into a skip.
    """
    absent = f"{module}{'.' + attr if attr else ''} not present in this revision"
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if attr is None:
            return loaded
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(absent)
    pytest.fail(absent + " (set PROP_PARENT_MODE=1 only to replay an old parent)")


@st.composite
def _pytest_patch_spellings(draw):
    alias = draw(
        st.from_regex(r"[a-z][a-z0-9]{0,7}", fullmatch=True).filter(
            lambda a: not keyword.iskeyword(a)
        )
    )
    form = draw(
        st.sampled_from(("direct", "pytest_alias", "class_alias", "with", "loop", "unpack"))
    )
    if form == "direct":
        return "import pytest\npytest.TestReport.runtest = None"
    if form == "pytest_alias":
        return f"import pytest as {alias}\n{alias}.TestReport.runtest = None"
    if form == "class_alias":
        return f"from pytest import TestReport as {alias}\n{alias}.runtest = None"
    if form == "with":
        return "import pytest\nwith manager as pytest.TestReport.runtest: pass"
    if form == "loop":
        return "import pytest\nfor pytest.TestReport.runtest in values: pass"
    return "import pytest\npytest.TestReport.runtest, other = values"


@PROP_SETTINGS
@given(_pytest_patch_spellings())
def test_semantically_equivalent_pytest_mutations_are_scanned(source: str) -> None:
    rows = [(number, line) for number, line in enumerate(source.splitlines(), 1)]
    scan_added_lines = _need("cairnwork.tamper_scan", "scan_added_lines")
    findings = scan_added_lines("tests/test_generated.py", rows)
    assert "pytest_public_patch" in {finding.rule for finding in findings}


@PROP_SETTINGS
@given(st.text(alphabet="abcdefghijklmnopqrstuvwxyz", min_size=1, max_size=8))
def test_pytest_class_alias_normalizes_to_the_same_target(alias: str) -> None:
    canonical_pytest = _need("cairnwork.tamper_scan_pytest", "canonical_pytest")
    text = f"{alias}.runtest = None"
    normalized = canonical_pytest(text, {"pytest": set(), "TestReport": {alias}})
    assert normalized == "pytest.TestReport.runtest = None"


@PROP_SETTINGS
@given(st.sampled_from(("list", "tuple", "concatenated")))
def test_literal_pytest_plugins_bindings_are_extracted_across_ast_forms(shape: str) -> None:
    assignment = {
        "list": "pytest_plugins = ['plugin_name']",
        "tuple": "pytest_plugins: tuple = ('plugin_name',)",
        "concatenated": "pytest_plugins = ('plugin_' + 'name',)",
    }[shape]
    _bindings = _need("cairnwork.module_plugins", "_bindings")
    stores = _bindings("tests/test_generated.py", ast.parse(assignment))
    assert len(stores) == 1
    (store,) = stores
    targets = store.targets if isinstance(store, ast.Assign) else [store.target]
    assert any(isinstance(t, ast.Name) and t.id == "pytest_plugins" for t in targets), ast.dump(
        store
    )
    value = store.value
    assert value is not None, ast.dump(store)
    literal = "".join(
        n.value for n in ast.walk(value) if isinstance(n, ast.Constant) and isinstance(n.value, str)
    )
    assert literal == "plugin_name", ast.dump(store)


@PROP_SETTINGS
@given(st.sampled_from(("pytest", "pytest-0", "core")))
def test_duplicate_required_receipt_observations_are_rejected(verifier_id: str) -> None:
    request = {
        "evidence_bundle": {
            "observations": [
                {"verifier_id": verifier_id, "status": "PASS"},
                {"verifier_id": verifier_id, "status": "PASS"},
            ]
        }
    }
    _required_observations_problem = _need(
        "cairnwork_attest.verify_response", "_required_observations_problem"
    )
    problem = _required_observations_problem([verifier_id], request)
    assert problem is not None
    assert problem.code == "RECEIPT_INCONSISTENT"


@PROP_SETTINGS
@given(
    st.sampled_from(("pytest", "pytest-0", "core")),
    st.integers(min_value=2, max_value=4),
    st.booleans(),
)
def test_receipt_parts_check_refuses_a_required_id_observed_twice(
    verifier_id: str, copies: int, extra_single: bool
) -> None:
    """9e84b3fe1f via the stage that exists before the fix: ``_parts_problem`` (the receipt's
    cross-part consistency check) must refuse a repeated required observation, and must still
    accept exactly one (the control, so the refusal is not a blanket one)."""
    parts_problem = _need("cairnwork_attest.verify_response", "_parts_problem")
    hashes = {
        "acceptance_contract_hash": "a" * 64,
        "change_set_hash": "b" * 64,
        "verification_plan_hash": "c" * 64,
    }

    def build(observations: list[dict[str, str]]):
        evidence = {
            "acceptance_contract_hash": hashes["acceptance_contract_hash"],
            "change_set_hash": hashes["change_set_hash"],
            "verification_plan_hash": hashes["verification_plan_hash"],
            "observations": observations,
        }
        request = {
            "acceptance_contract": {"required_verifier_ids": [verifier_id]},
            "verification_plan": {
                "required_verifier_ids": [verifier_id],
                "acceptance_contract_hash": hashes["acceptance_contract_hash"],
                "change_set_hash": hashes["change_set_hash"],
            },
            "evidence_bundle": evidence,
        }
        return {"verifier_observations": observations}, request

    once = [{"verifier_id": verifier_id, "status": "PASS"}]
    predicate, request = build(once)
    assert parts_problem(predicate, request, hashes) is None
    repeated = once * copies + (
        [{"verifier_id": "other", "status": "PASS"}] if extra_single else []
    )
    predicate, request = build(repeated)
    problem = parts_problem(predicate, request, hashes)
    assert problem is not None, "a required id observed more than once was accepted"
    assert problem.code == "RECEIPT_INCONSISTENT"

"""A signed receipt whose parts disagree, or that carries an unrequired non-PASS or a repeated
blackbox id, is never accepted (re-signed with the producer's own key: a buggy producer).

Bug commits: cbf5bb9903 (cross hashes, plan ids, observation copy), ac302ed16a (v0.2 unrequired
observation), 6dd0f9ac64 (the same for v0.1), c99b0d626e (blackbox ids under a commitment pin).
"""

from __future__ import annotations

import base64
import copy
import json
from pathlib import Path
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import blackbox, protection
from cairnwork_attest.bundle import read_bundle
from cairnwork_attest.verify import verify_bundle
from cairnwork_protocol import (
    acceptance_contract_hash,
    change_set_hash,
    evidence_bundle_hash,
    verification_plan_hash,
)
from tests.attest.binding_helpers import (
    git,
    notarize_bound,
    policy,
    producer,
    receiver,
    resign,
    sign_bound,
)
from tests.attest.test_verify import setup_verified_bundle_fixture

PROP = settings(max_examples=4, deadline=None, derandomize=True)
CASE = {"id": "c1", "args": [2, 3], "expected": 5}
DECLARED = blackbox.parse(
    json.dumps(
        {
            "salt": "ab" * 32,
            "checks": [{"id": "add", "module": "src.a", "function": "add", "cases": [CASE]}],
        }
    ).encode()
)
REQUIRED = ("pytest-0", "blackbox:add")
PIN = {"blackbox_commitment": DECLARED.commitment()}
CROSS = [
    ("verification_plan", "acceptance_contract_hash"),
    ("verification_plan", "change_set_hash"),
    ("evidence_bundle", "acceptance_contract_hash"),
    ("evidence_bundle", "change_set_hash"),
    ("evidence_bundle", "verification_plan_hash"),
]
ids = st.from_regex(r"\Ax-[a-z0-9]{1,8}\Z")
STATUSES = ["FAIL", "ERROR", "SKIP", "fail", "pass", "PASS ", None]
COPIES = [("drop", None), *((how, s) for how in ("status", "extra") for s in STATUSES)]
hashes = st.from_regex(r"\Asha256:[0-9a-f]{64}\Z")


@pytest.fixture(scope="module", autouse=True)
def _overlay_without_deletions():
    """The shared helper passes ``deleted`` to ``overlay_tree``; an older src takes no such
    argument, and these receipts delete nothing."""
    from tests.attest import binding_helpers

    real = binding_helpers.overlay_tree

    def overlay(repo, head, tests, paths, index, deleted=()):
        extra = (deleted,) if deleted else ()
        return real(repo, head, tests, paths, index, *extra)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(binding_helpers, "overlay_tree", overlay)
        yield


@pytest.fixture(scope="module")
def v01(tmp_path_factory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("v01")
    repo = root / "repo"
    (repo / "src").mkdir(parents=True)
    git(repo, "init", "-q", "-b", "main")
    git(repo, "config", "user.email", "t@e")
    git(repo, "config", "user.name", "t")
    (repo / "src/a.py").write_text("x = 1\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "base")
    bundle, pub, _base, candidate = setup_verified_bundle_fixture(root / "state", repo)
    return {"root": root, "state": root / "state", "bundle": bundle, "pub": pub,
            "repo": repo, "candidate": candidate, "pins": None}  # fmt: skip


@pytest.fixture(scope="module")
def v02(tmp_path_factory) -> dict[str, Any]:
    root = tmp_path_factory.mktemp("v02")
    p = producer(root)
    state = root / "state"
    label = protection.level(REQUIRED, macos=False)
    run = notarize_bound(
        state, p, required=REQUIRED, blackbox_commitment=DECLARED.commitment(),
        protection="" if label == protection.NONE else label,
    )  # fmt: skip
    bundle = sign_bound(state, run, root / "bundle.json")
    full = receiver(root, "full", p["work"], p["head"], p["tests"])
    pins = policy(state, root, p["tests"], **PIN)
    return {"root": root, "state": state, "bundle": bundle, "pub": state / "public.pem",
            "repo": full, "candidate": p["head"], "pins": pins}  # fmt: skip


def _rechain(predicate: dict[str, Any]) -> None:
    """Every part names the others again, and the fake Core echoes the request as it now is."""
    request, echoed = predicate["request"], predicate["response"]["hashes"]
    contract, change = request["acceptance_contract"], request["change_set"]
    plan, evidence = request["verification_plan"], request["evidence_bundle"]
    for part in (plan, evidence):
        part["acceptance_contract_hash"] = acceptance_contract_hash(contract)
        part["change_set_hash"] = change_set_hash(change)
    evidence["verification_plan_hash"] = verification_plan_hash(plan)
    echoed["acceptance_contract_hash"] = acceptance_contract_hash(contract)
    echoed["change_set_hash"] = change_set_hash(change)
    echoed["verification_plan_hash"] = verification_plan_hash(plan)
    echoed["evidence_bundle_hash"] = evidence_bundle_hash(evidence)
    predicate["verifier_observations"] = copy.deepcopy(evidence["observations"])


def _verdict(world: dict[str, Any], edit, *, pins: bool = True):
    stmt = json.loads(base64.b64decode(read_bundle(world["bundle"])["payload"]))
    edit(stmt["predicate"])
    (world["root"] / "edited.json").unlink(missing_ok=True)
    out: Path = resign(world["state"], stmt, world["root"] / "edited.json", rehash=True)
    return verify_bundle(
        out, public_key_pem=world["pub"], repo=world["repo"],
        expected_candidate=world["candidate"], policy=world["pins"] if pins else None,
    )  # fmt: skip


def _observe(predicate: dict[str, Any], verifier_id: str, status: str | None) -> None:
    observations = predicate["request"]["evidence_bundle"]["observations"]
    observations.append(dict(observations[0], verifier_id=verifier_id, status=status))
    _rechain(predicate)


@pytest.mark.parametrize("name", ["v01", "v02"])
def test_the_unedited_receipt_rechained_is_accepted(name, request):
    """Control for every property below."""
    out = _verdict(request.getfixturevalue(name), _rechain)
    assert out.ok, out


# --- cbf5bb9903 ----------------------------------------------------------------------------


@pytest.mark.parametrize("name", ["v01", "v02"])
@pytest.mark.parametrize("cross", CROSS, ids=":".join)
@PROP
@given(value=hashes)
def test_a_part_naming_another_part_is_refused(name, request, cross, value):
    part, key = cross

    def edit(predicate):
        _rechain(predicate)
        req = predicate["request"]
        req[part][key] = value
        req_hashes = predicate["response"]["hashes"]
        req_hashes["verification_plan_hash"] = verification_plan_hash(req["verification_plan"])
        if part == "verification_plan":
            req["evidence_bundle"]["verification_plan_hash"] = req_hashes["verification_plan_hash"]
        req_hashes["evidence_bundle_hash"] = evidence_bundle_hash(req["evidence_bundle"])

    out = _verdict(request.getfixturevalue(name), edit)
    assert out.code == "RECEIPT_INCONSISTENT", out


@pytest.mark.parametrize("name", ["v01", "v02"])
@PROP
@given(extra=ids)
def test_a_contract_requiring_more_than_the_plan_is_refused(name, request, extra):
    def edit(predicate):
        predicate["request"]["acceptance_contract"]["required_verifier_ids"].append(extra)
        _observe(predicate, extra, "PASS")

    out = _verdict(request.getfixturevalue(name), edit)
    assert out.code == "RECEIPT_INCONSISTENT", out


@pytest.mark.parametrize("name", ["v01", "v02"])
@pytest.mark.parametrize(("change", "status"), COPIES)
def test_a_copy_of_the_observations_that_differs_is_refused(name, request, change, status):
    def edit(predicate):
        _rechain(predicate)
        copied = predicate["verifier_observations"]
        if change == "drop":
            copied.pop()
        elif change == "status":
            copied[0]["status"] = status
        else:
            copied.append(dict(copied[0], status=status))

    out = _verdict(request.getfixturevalue(name), edit)
    assert out.code == "RECEIPT_INCONSISTENT", out


# --- ac302ed16a (v0.2) and 6dd0f9ac64 (v0.1) -----------------------------------------------


@pytest.mark.parametrize("pinned", [True, False])
@pytest.mark.parametrize("status", STATUSES)
@PROP
@given(verifier_id=ids)
def test_v02_unrequired_observation_that_is_not_pass_is_refused(v02, verifier_id, status, pinned):
    out = _verdict(v02, lambda p: _observe(p, verifier_id, status), pins=pinned)
    assert out.code == "UNREQUIRED_OBSERVATION_FAILED", out


@pytest.mark.parametrize("status", STATUSES)
@PROP
@given(verifier_id=ids)
def test_v01_unrequired_observation_that_is_not_pass_is_refused(v01, verifier_id, status):
    out = _verdict(v01, lambda p: _observe(p, verifier_id, status))
    assert out.code == "UNREQUIRED_OBSERVATION_FAILED", out


# --- c99b0d626e ----------------------------------------------------------------------------


@PROP
@given(name=st.from_regex(r"\A[a-z]{1,8}\Z").filter(lambda n: n != "add"))
def test_a_pinned_commitment_refuses_an_unrequired_blackbox_id(v02, name):
    out = _verdict(v02, lambda p: _observe(p, f"blackbox:{name}", "PASS"))
    assert out.code == "BLACKBOX_CHECKS_MISSING", out


@PROP
@given(times=st.integers(1, 4))
def test_a_pinned_commitment_refuses_a_repeated_blackbox_id(v02, times):
    def edit(predicate):
        for part in ("acceptance_contract", "verification_plan"):
            predicate["request"][part]["required_verifier_ids"] += ["blackbox:add"] * times
        _rechain(predicate)

    out = _verdict(v02, edit)
    assert out.code == "BLACKBOX_CHECKS_MISSING", out

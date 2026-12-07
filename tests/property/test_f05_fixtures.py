"""F05 (last MISSED commits): fixtures for commits the earlier property files could not reach.

Each test builds the smallest public input that the commit's rule refuses and that its parent
accepts (or, for a rule that needs the parent's own code path, the parent's observable result).
Parent replay: PROP_PARENT_MODE=1 turns an absent target into a skip; main must stay green.

Commits covered here: d08590c463 (conftest names and plain annotations, #916); see the
attest-side tests in the same file for ba08354174 and 896cf51112.
"""

from __future__ import annotations

import dataclasses
import os
import re
import subprocess
from pathlib import Path
from typing import Any

import pytest


def _need(module: str, attr: str | None = None) -> Any:
    """Import ``module`` (or ``attr``). An absent target is a failure unless PROP_PARENT_MODE=1."""
    import importlib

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


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args], check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, files: dict[str, str], message: str) -> str:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.email=t@e", "-c", "user.name=t", "commit", "-q", "-m", message)
    return _git(repo, "rev-parse", "HEAD")


def _repo(tmp_path: Path) -> Path:
    repo = tmp_path / "r"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    return repo


# --- d08590c463: a test-commit conftest may not take a name the base binds or its tests request,
# and an annotation must be plain (names, attributes, literals, subscripts and |).

BASE_CONFTEST = (
    "import pytest\nSTRICT = True\n\n\n@pytest.fixture\ndef check():\n"
    "    def _c(v):\n        if STRICT:\n            assert v.is_valid()\n\n    return _c\n"
)
BASE_TEST = "def test_old(check, tmp_path):\n    check(object)\n"


def _conftest_refusal(tmp_path: Path, addition: str, path: str = "tests/conftest.py") -> str:
    """Return the refusal detail, or '' when check_conftests accepts the test commit."""
    check = _need("cairnwork.conftest_check", "check_conftests")
    rejected = _need("cairnwork.deferred_overlay", "TestCommitRejected")
    repo = _repo(tmp_path)
    base = _commit(
        repo, {"tests/conftest.py": BASE_CONFTEST, "tests/test_old.py": BASE_TEST}, "base"
    )
    commit = _commit(repo, {path: BASE_CONFTEST + addition}, "tests")
    try:
        check(repo, base, commit, [path])
    except rejected as exc:
        return str(exc)
    return ""


# Shapes the rule refuses: a rebound base name, a fixture name a base test requests, and an
# annotation that calls a dunder through an operator (no Call node).
D08_REFUSED = {
    "rebinds a constant the base binds": ("\nSTRICT = False\n", r"a name the base binds"),
    "fixture named like a builtin the base test requests": (
        "\n\n@pytest.fixture\ndef tmp_path():\n    return 1\n",
        r"a name the base binds or a base test requests",
    ),
    "module annotation with an operator": (
        "\nX: 1 + 1 = 0\n",
        r"annotation that is not a plain name",
    ),
}
D08_ACCEPTED = {
    "plain module annotation": "\nX: int = 0\n",
    "a new fixture with a fresh name": "\n\n@pytest.fixture\ndef fresh_thing():\n    return 1\n",
}


@pytest.mark.parametrize("shape", sorted(D08_REFUSED))
def test_d08590_conftest_refuses_rebinding_or_operator_annotation(tmp_path, shape):
    addition, pattern = D08_REFUSED[shape]
    detail = _conftest_refusal(tmp_path, addition)
    assert re.search(pattern, detail), f"expected refusal {pattern!r}, got {detail!r}"


@pytest.mark.parametrize("shape", sorted(D08_ACCEPTED))
def test_d08590_conftest_still_accepts_plain_additions(tmp_path, shape):
    assert _conftest_refusal(tmp_path, D08_ACCEPTED[shape]) == ""


# --- ba08354174: the receipt receiver refuses a deleted name the producer refuses (a conftest,
# a .pth, a site name) in both modes; it used to check the deleted list for shape only. The
# receipt is produced by the notary (not edited), so only the receiver's rule can refuse it.


def _deleting_world(tmp_path: Path, deleted: str) -> dict[str, Any]:
    helpers = "tests.attest.binding_helpers"
    import inspect

    if "deleted" not in inspect.signature(_need(helpers, "notarize_bound")).parameters:
        # the parent's helper cannot notarize a deletion: absent here, not a refusal
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip("notarize_bound has no deleted= in this revision")
        pytest.fail("notarize_bound lacks deleted=")
    commit_on, git, notarize_bound, producer, sign_bound = (
        _need(helpers, n) for n in ("commit_on", "git", "notarize_bound", "producer", "sign_bound")
    )
    p = producer(tmp_path)
    work = p["work"]
    base = commit_on(work, p["base"], {deleted: "import pytest\n"}, "base has the deleted name")
    head = commit_on(work, base, {"src/a.py": "x = 2\n"}, "fix")
    git(work, "checkout", "-q", "--detach", base)
    git(work, "rm", "-q", deleted)
    (work / "tests").mkdir(exist_ok=True)
    (work / "tests/test_new.py").write_text("def test_new():\n    pass\n", encoding="utf-8")
    git(work, "add", "-A")
    git(work, "commit", "-q", "-m", "tests delete " + deleted)
    tests = git(work, "rev-parse", "HEAD")
    git(work, "branch", f"b-{tests[:10]}", tests)
    p.update(base=base, head=head, tests=tests)
    state = tmp_path / "state"
    run = notarize_bound(
        state, p, paths=("tests/test_new.py",), deleted=(deleted,), unchecked=False
    )
    bundle = sign_bound(state, run, tmp_path / "bundle.json")
    return {"state": state, "bundle": bundle, "pub": state / "public.pem", "head": head,
            "tests": tests,
            "conf": _need(helpers, "receiver")(tmp_path, "conf", work, head)}  # fmt: skip


def _check_conf(w: dict[str, Any], tmp_path: Path):
    verify_bundle = _need("cairnwork_attest.verify", "verify_bundle")
    policy = _need("tests.attest.binding_helpers", "policy")
    pol = policy(w["state"], tmp_path, w["tests"], test_roots=["tests/"])
    return verify_bundle(
        w["bundle"],
        public_key_pem=w["pub"],
        repo=w["conf"],
        expected_candidate=w["head"],
        policy=pol,
    )


def test_ba08_control_a_notarized_test_file_deletion_verifies(tmp_path):
    """Control: a deletion the producer accepts (tests/test_a.py) still verifies in conf mode."""
    w = _deleting_world(tmp_path, "tests/test_a.py")
    assert _check_conf(w, tmp_path).ok


@pytest.mark.parametrize(
    "deleted", ["tests/conftest.py", "tests/x.pth", "tests/sitecustomize/x.py"]
)
def test_ba08_receiver_refuses_deleted_name_the_producer_refuses(tmp_path, deleted):
    w = _deleting_world(tmp_path, deleted)
    result = _check_conf(w, tmp_path)
    assert not result.ok, f"receiver accepted deleted {deleted!r}: {result}"


# --- 896cf51112: verify_record refuses when the notary row differs between its two reads (the
# record read, then the verdict read). The second read is replaced by a verdict whose one value
# differs; only the parent's missing comparison lets that through.


def _notarized_row(tmp_path: Path) -> tuple[Path, dict[str, Any]]:
    notarize_bound = _need("tests.attest.binding_helpers", "notarize_bound")
    producer = _need("tests.attest.binding_helpers", "producer")
    state = tmp_path / "state"
    return state, notarize_bound(state, producer(tmp_path))


def _verify(state: Path, run: dict[str, Any]) -> Any:
    verify_record = _need("cairnwork_attest.record", "verify_record")
    core = _need("tests.attest.test_verify", "CORE_IDENTITY")
    return verify_record(
        state / "notary.sqlite", run["task"], run["attempt"],
        expected_candidate=run["binding"]["head"], core_identity=core,
    )  # fmt: skip


def test_896_control_an_unchanged_row_verifies(tmp_path):
    state, run = _notarized_row(tmp_path)
    assert _verify(state, run) is not None


@pytest.mark.parametrize(("field", "value"), [("http_status", 599), ("status", "changed-between")])
def test_896_refuses_a_row_that_differs_between_the_two_reads(tmp_path, monkeypatch, field, value):
    notary_cls = _need("cairnwork.notary", "Notary")
    malformed = _need("cairnwork_attest.record", "RecordMalformed")
    state, run = _notarized_row(tmp_path)
    original = notary_cls.verdict

    def second_read_differs(self, *args, **kwargs):
        verdict = original(self, *args, **kwargs)
        return dataclasses.replace(verdict, **{field: value}) if verdict is not None else verdict

    monkeypatch.setattr(notary_cls, "verdict", second_read_differs)
    with pytest.raises(malformed, match="differs between the two reads"):
        _verify(state, run)

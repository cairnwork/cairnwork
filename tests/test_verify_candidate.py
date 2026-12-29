"""``cairnwork-verify``: judge a commit made elsewhere with the checks Cairnwork
applies to its own worker's output, without a worker and without a ledger record."""

import json
import subprocess
from typing import Any, cast

import pytest
from _child_python import run_module
from conftest import commit_change, git
from core_http_server import core_http_server
from test_deferred_tests import CHECK, REGRESSION, make_test_commit
from verify_helpers import FIX, base_of, candidate, has_object, verify

from cairnwork import p2p_selection
from cairnwork import verify_candidate as verify_module
from cairnwork.gitcmd import GitCommandError
from cairnwork.intake import Intake
from cairnwork.ownership import OwnershipLedger
from cairnwork.pipeline import TaskRejected
from cairnwork.textclean import shown
from cairnwork.verify_candidate import verify_candidate

sandbox = pytest.mark.sandbox
HIDDEN = ["a\u202eb", "a\nb", "a\x1b[31mb"]


def _raise_git_error(detail):
    def raise_error(*_args, **_kwargs):
        raise GitCommandError(detail)

    return raise_error


@pytest.mark.parametrize("text", HIDDEN)
def test_scratch_git_error_shows_exception_safely(monkeypatch, tmp_path, text):
    monkeypatch.setattr(verify_module, "run_git", _raise_git_error(text))
    with pytest.raises(verify_module.WorkspaceError) as info:
        with verify_module._scratch(
            verify_module.Intake(tmp_path),
            tmp_path,
            tmp_path,
            cast(Any, type("Task", (), {"base_commit": "b" * 40})()),
            "c" * 40,
            "scratch",
        ):
            pass
    message = str(info.value)
    assert "\\u202e" in message or "\\x0a" in message or "\\x1b" in message
    assert "\n" not in message and "\x1b" not in message and "\u202e" not in message


@pytest.mark.parametrize("text", HIDDEN)
def test_check_parent_git_error_shows_candidate_repo_and_exception(monkeypatch, tmp_path, text):
    monkeypatch.setattr(verify_module, "run_git", _raise_git_error(text))
    with pytest.raises(verify_module.WorkspaceError) as info:
        verify_module._check_parent(tmp_path, "b" * 40, "safe-candidate")
    message = str(info.value)
    assert "\\u202e" in message or "\\x0a" in message or "\\x1b" in message or "\\\\n" in message
    assert "\n" not in message and "\x1b" not in message and "\u202e" not in message


@pytest.mark.parametrize("text", HIDDEN)
def test_check_parent_rejection_shows_candidate_and_parent_list(monkeypatch, tmp_path, text):
    monkeypatch.setattr(
        verify_module, "run_git", lambda *_args, **_kwargs: f"safe-candidate {text}\n"
    )
    with pytest.raises(verify_module.CandidateRejected) as info:
        verify_module._check_parent(tmp_path, "b" * 40, "safe-candidate")
    parents = f"safe-candidate {text}\n".split()[1:]
    expected = (
        f"NOT_ONE_COMMIT_ON_BASE: parents of 'safe-candidate' are {', '.join(map(shown, parents))}"
    )
    assert str(info.value) == expected  # one escape per parent, not a list repr


@pytest.mark.parametrize("text", HIDDEN)
def test_check_parent_error_shows_repo_path(monkeypatch, tmp_path, text):
    monkeypatch.setattr(verify_module, "run_git", _raise_git_error("safe error"))
    with pytest.raises(verify_module.WorkspaceError) as info:
        verify_module._check_parent(tmp_path / text, "b" * 40, "safe-candidate")
    message = str(info.value)
    assert "\\u202e" in message or "\\x0a" in message or "\\x1b" in message
    assert "\n" not in message and "\x1b" not in message and "\u202e" not in message


@pytest.mark.parametrize("text", HIDDEN)
def test_check_parent_error_shows_candidate(monkeypatch, tmp_path, text):
    monkeypatch.setattr(verify_module, "run_git", _raise_git_error("safe error"))
    with pytest.raises(verify_module.WorkspaceError) as info:
        verify_module._check_parent(tmp_path, "b" * 40, text)
    message = str(info.value)
    assert "\\u202e" in message or "\\x0a" in message or "\\x1b" in message
    assert "\n" not in message and "\x1b" not in message and "\u202e" not in message


def no_ledger_trace(state):
    ledger = state / "ownership.sqlite"
    assert not ledger.exists() or OwnershipLedger(ledger).in_flight() == []
    assert not (state / "requests").exists() or not list((state / "requests").iterdir())


@sandbox
def test_a_correct_candidate_is_verified_and_leaves_no_task_behind(project, state):
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX})
    code, out = verify(state, project, base, cand)
    assert code == 0, out
    assert out["verified"] is True and out["status"] == "VERIFIED"
    assert out["core_status"] == "VERIFIED" and out["reason"] == "CORE_VERIFIED"
    no_ledger_trace(state)
    route = subprocess.run(
        run_module("cairnwork.route") + ["--state", str(state), "in-flight"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert json.loads(route.stdout)["count"] == 0


def test_a_file_outside_the_scope_is_refused(project, state):
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX, "src/other.py": "x = 1\n"})
    code, out = verify(state, project, base, cand)
    assert code == 2 and out["verified"] is False and out["status"] == "REFUSED"
    assert out["reason"].startswith("OUT_OF_SCOPE") and out["core_status"] == ""


def test_a_missing_verifier_interpreter_is_an_explicit_refusal(project, state):
    base = base_of(project)
    path = "src/deep/pkg/module.py"
    cand = candidate(project, base, {path: "value = 1\n"})
    (state / "config.json").write_text(json.dumps({"verifier_python": "/missing/python"}))
    code, out = verify(state, project, base, cand, allowed=(path,))
    assert code == 2 and out["status"] == "REFUSED"
    assert out["reason"].startswith("VERIFIER_ENVIRONMENT_ERROR")
    assert out["verified"] is False


def test_a_deletion_is_refused(project, state):
    base = base_of(project)
    cand = candidate(project, base, delete=("src/b.py",))
    code, out = verify(state, project, base, cand, allowed=("src/b.py",))
    assert code == 2 and out["status"] == "REFUSED"
    assert out["reason"].startswith("DELETION_FORBIDDEN")


def test_a_candidate_that_is_not_one_commit_on_the_base_is_refused(project, state):
    base = base_of(project)
    first = candidate(project, base, {"src/calc.py": FIX})
    git(project, "checkout", "-q", "--detach", first)
    second = commit_change(project, {"src/calc.py": FIX + "\n"})
    git(project, "branch", "two", second)
    git(project, "checkout", "-q", "main")
    code, out = verify(state, project, base, second)
    assert code == 2 and out["reason"].startswith("NOT_ONE_COMMIT_ON_BASE")


def test_malformed_input_is_a_usage_error_or_a_refusal(project, state):
    base = base_of(project)
    code, out = verify(state, project, base, "not-a-commit")
    assert code == 2 and out["error"] == "BAD_CANDIDATE"
    cand = candidate(project, base, {"src/calc.py": FIX})
    code, out = verify(state, project, base, cand, allowed=("tests/test_calc.py",))
    assert code == 2 and out["error"] == "PROTECTED_VERIFIER_INPUT"
    done = subprocess.run(
        run_module("cairnwork.verify_cli") + ["--state", str(state), "run"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    assert done.returncode == 3 and json.loads(done.stdout)["error"] == "USAGE"


@sandbox
def test_a_verifier_that_fails_is_not_verified(project, state):
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": "def add(a, b):\n    return a - b\n"})
    code, out = verify(state, project, base, cand)
    assert code == 2 and out["verified"] is False and out["status"] == "FAILED"
    assert out["core_status"] != "VERIFIED"


@sandbox
def test_a_verifier_with_a_skipped_test_is_not_verified(project, state):
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX})
    code, out = verify(
        state, project, base, cand, tests=("python3 -m pytest -q tests/test_skip.py",)
    )
    assert code == 2 and out["verified"] is False and out["core_status"] != "VERIFIED"


@sandbox
def test_deferred_tests_are_laid_over_the_candidate_and_a_failing_one_refuses(project, state):
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    wrong = candidate(project, base, {"src/calc.py": "def add(a, b):\n    return a * b\n"})
    verifier = " ".join(CHECK[0][1])
    code, out = verify(state, project, base, wrong, "--test-commit", test_commit, tests=(verifier,))
    assert code == 2 and out["verified"] is False and out["core_status"] != "VERIFIED"
    assert out["judged_commit"] != wrong  # the tests were laid over it


@sandbox
def test_deferred_tests_that_pass_on_the_candidate_verify_the_combined_commit(project, state):
    base, test_commit = make_test_commit(project, {"tests/test_regression.py": REGRESSION})
    cand = candidate(project, base, {"src/calc.py": FIX})
    verifier = " ".join(CHECK[0][1])
    code, out = verify(state, project, base, cand, "--test-commit", test_commit, tests=(verifier,))
    assert code == 0, out
    assert out["judged_commit"] != cand  # the tests were laid over it, in the scratch clone
    assert not has_object(project, out["judged_commit"])  # which left nothing behind
    git(project, "fetch", "-q", "origin", test_commit)  # now it is in the source repository
    code, again = verify(
        state, project, base, cand, "--test-commit", test_commit, tests=(verifier,)
    )
    assert code == 2 and again["reason"].startswith("TEST_COMMIT_ALREADY_EXPOSED")


@sandbox
def test_a_tampered_core_response_is_not_verified(project, state, tmp_path):
    def tamper(response):
        hashes = {**response["hashes"], "change_manifest_hash": "sha256:" + "0" * 64}
        return {**response, "hashes": hashes}

    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX})
    with core_http_server(tmp_path, tamper=tamper) as (url, token_file):
        config = {"verifier_account": False, "core_url": url, "core_token_file": str(token_file)}
        (state / "config.json").write_text(json.dumps(config))
        code, out = verify(state, project, base, cand)
    assert code == 2 and out["verified"] is False
    assert (
        out["reason"] == "CORE_MANIFEST_HASH_MISMATCH"
    )  # Core said VERIFIED; the binding check overrides


def test_a_patch_using_a_verdict_forging_api_is_refused_with_its_own_code(project, state):
    base = base_of(project)
    forged = FIX + "\nimport os\nos._exit(0)\n"
    cand = candidate(project, base, {"src/calc.py": forged})
    code, out = verify(state, project, base, cand)
    assert code == 2 and out["verified"] is False and out["status"] == "REFUSED"
    assert out["reason"].startswith("VERIFIER_TAMPER_API") and "src/calc.py:" in out["reason"]
    assert "[os_exit]" in out["reason"] and out["core_status"] == ""


def test_the_run_reports_sandbox_only_when_no_verifier_account_is_used(project, state):
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX, "src/other.py": "x = 1\n"})
    code, out = verify(state, project, base, cand)
    assert code == 2 and out["status"] == "REFUSED"
    assert out["verifier_mode"] == "sandbox_only"


def test_the_run_reports_account_when_a_verifier_account_object_is_used(
    project, state, monkeypatch, tmp_path
):
    from types import SimpleNamespace

    from cairnwork import verify_candidate as vc
    from cairnwork.intake import Intake

    fake: Any = SimpleNamespace(
        python=None, run_root=tmp_path / "account-runs"
    )  # never used for real
    monkeypatch.setattr(Intake, "verifier_account", lambda self: fake)
    monkeypatch.setattr(vc, "precheck", lambda *args: None)
    seen, marked = [], vc._marked  # #2271: the run's own account reaches the marker's end check
    monkeypatch.setattr(
        vc, "_marked", lambda i, a, account: seen.append(account) or marked(i, a, account)
    )
    base = base_of(project)
    cand = candidate(project, base, {"src/calc.py": FIX, "src/other.py": "x = 1\n"})
    out = vc.verify_candidate(
        Intake(state),
        repo=project, base=base, candidate=cand,
        allowed_files=("src/calc.py",),
        verifiers=(("v", ("python3", "-m", "pytest", "-q", "tests/test_calc.py")),),
    )  # fmt: skip
    assert out["status"] == "REFUSED" and out["verifier_mode"] == "account"
    assert seen == [fake]


@pytest.mark.parametrize("mode", [m for m in p2p_selection.MODES if m != "off"])
def test_a_task_naming_a_reserved_p2p_verifier_id_is_refused(state, project, mode):
    vid = f"p2p-{mode}"
    argv = ("python3", "-m", "pytest", "tests/test_calc.py")
    with pytest.raises(TaskRejected) as got:
        verify_candidate(
            Intake(state), repo=project, base="0" * 40, candidate="1" * 40,
            allowed_files=("src/calc.py",), verifiers=(("pytest", argv), (vid, argv)),
        )  # fmt: skip
    assert got.value.code == "BAD_VERIFIER" and vid in str(got.value)


@pytest.mark.parametrize("text", HIDDEN)
def test_check_parent_rejection_shows_hidden_candidate_name(monkeypatch, tmp_path, text):
    monkeypatch.setattr(verify_module, "run_git", lambda *_args, **_kwargs: "x y\n")
    with pytest.raises(verify_module.CandidateRejected) as info:
        verify_module._check_parent(tmp_path, "b" * 40, text)
    message = str(info.value)
    assert "\n" not in message and "\x1b" not in message and "\u202e" not in message


@pytest.mark.parametrize(
    "bad", ["HEAD", "main", "--output=x", "abc1234", "a" * 39 + " ", "a" * 40 + "\n"]
)
def test_import_paths_with_a_non_hex_base_is_bad_base_and_never_reaches_git(
    state, project, monkeypatch, bad
):
    import cairnwork.import_path_tree as tree

    def boom(*args, **kwargs):
        raise AssertionError("git called before the base was validated")

    monkeypatch.setattr(tree, "run_git", boom)
    with pytest.raises(TaskRejected) as got:
        verify_candidate(
            Intake(state), repo=project, base=bad, candidate="1" * 40,
            allowed_files=("src/calc.py",), verifiers=(("pytest", ("python3", "-m", "pytest")),),
            import_paths=("src",),
        )  # fmt: skip
    assert got.value.code == "BAD_BASE"


def test_import_paths_with_a_real_base_still_reaches_the_tree_check(state, project):
    with pytest.raises(TaskRejected) as got:
        verify_candidate(
            Intake(state), repo=project, base=base_of(project), candidate="1" * 40,
            allowed_files=("src/calc.py",), verifiers=(("pytest", ("python3", "-m", "pytest")),),
            import_paths=("tests",),
        )  # fmt: skip
    assert got.value.code == "BAD_IMPORT_PATH"


@pytest.mark.parametrize("bad", [None, 123, b"a" * 40])
def test_import_paths_with_a_non_string_base_is_bad_base(state, project, bad):
    with pytest.raises(TaskRejected) as got:
        verify_candidate(
            Intake(state), repo=project, base=bad, candidate="1" * 40,
            allowed_files=("src/calc.py",), verifiers=(("pytest", ("python3", "-m", "pytest")),),
            import_paths=("src",),
        )  # fmt: skip
    assert got.value.code == "BAD_BASE"

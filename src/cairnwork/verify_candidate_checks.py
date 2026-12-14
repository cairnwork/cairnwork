"""Small pre-burn checks for the external candidate verification entry point."""

import subprocess
from typing import Any

from cairnwork.deferred_tests import check_roots_on_base
from cairnwork.import_path_tree import ImportPathError, require_plain_dirs
from cairnwork.intake_request import IntakeRefused
from cairnwork.issue_task import check_verify_import_paths
from cairnwork.pipeline import TaskRejected, check_task
from cairnwork.preburn_source import source_problem
from cairnwork.workspace import Attempt, check_candidate_commit
from cairnwork_protocol.ids import ID_RULE, core_ids


def require_core_ids(verifiers):
    """Require verifier ids accepted by Core before anything runs (#490)."""
    if not core_ids([vid for vid, _ in verifiers]):
        raise TaskRejected("BAD_VERIFIER", f"verifier {ID_RULE}")


def check_task_for_verify(task, python):
    """Translate verifier setup failures to explicit refusals before any tests are burned."""
    try:
        return check_task(task, verifier_python=python)
    except OSError as exc:
        raise TaskRejected("VERIFIER_ENVIRONMENT_ERROR", str(exc)) from exc


def validate_import_paths(repo, base, import_paths, test_roots):
    """Validate caller-provided import paths before task construction."""
    try:
        check_verify_import_paths(list(import_paths), test_roots)
        if import_paths:
            require_plain_dirs(repo, base, import_paths)
    except (ValueError, ImportPathError) as exc:
        raise TaskRejected("BAD_IMPORT_PATH", str(exc)) from exc


def check_before_clone(task, candidate, python):
    """The cheap refusals that need no clone: roots on base, then the candidate commit (#488)."""
    check_roots_on_base(task.repo, task.base_commit, task.test_roots)
    no_clone: Any = Attempt("", task.base_commit, None, ())  # type: ignore[arg-type]
    check_candidate_commit(task.repo, no_clone, candidate, task.allowed_files, python=python)


def require_test_runner(python: str) -> None:
    """#2042: before the test commit is burned, the verifier's own Python must import pytest. A
    missing runner is a setup fault; the base run that would report it comes only after the burn.
    The probe runs -I, so it reads neither the base nor the candidate."""
    try:  # noqa: S603 - the verifier's interpreter, as the base run would use
        ok = (
            subprocess.run(
                [python, "-I", "-c", "import pytest"], capture_output=True, timeout=60, check=False
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        ok = False
    if not ok:
        raise IntakeRefused(
            "TEST_RUNNER_UNAVAILABLE",
            "the verifier's Python cannot import pytest: install pytest in the verifier "
            "environment. The test commit was not consumed: retry with the same one.",
        )


def require_test_source(task: Any, python: str | None = None) -> None:
    """Before the test commit is burned (#332, #2042): a strict store refuses a commit it does not
    hold, and a commit with no source (preburn_source.py) can only fail to arrive after the burn.
    That is a setup fault, not a verdict on the candidate: refuse it now, while the commit is still
    unused (the caller has checked it is not local). ``python`` None: no runner check here; a
    verifier account's own Python is probed as the account by account_check.precheck."""
    store = task.test_store
    if store:
        store.require_imported(task.test_commit)
    if problem := source_problem(task):
        raise IntakeRefused(*problem)
    if python is not None:  # the runner, also before the burn (#2042)
        require_test_runner(python)

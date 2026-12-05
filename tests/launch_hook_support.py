"""#2095 helpers: real sandboxed verifier runs of a candidate that adds a stdlib-named package
member (``pkg/json.py``) and a test that launches a child which would import it."""

import os
import sys

from conftest import commit_change, git

from cairnwork.verifiers import VerifierSpec, run_verifiers
from cairnwork.verify_context import VerifyContext

SHADOW = {"pkg/__init__.py": "", "pkg/json.py": "SHADOW = True\n"}
CHILD = '[sys.executable, "-c", "import json; assert json.SHADOW"], cwd="pkg", check=True'
SHELL = "cd pkg && {py} -c 'import json; assert json.SHADOW'"
# only 3.14 audits _posixsubprocess.fork_exec, so only there is the install probe live
EVENT = sys.version_info >= (3, 14)


def symlink(repo, link, target):
    path = repo / link
    path.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, path)


def run_candidate(repo, tmp_path, files, test_text, *, base=True, links=()):
    """One sandboxed run of tests/test_d.py on a commit that adds ``files`` (base_commit set as
    ``VerifyContext.of`` does). Returns (run, base commit, head commit)."""
    base_commit = git(repo, "rev-parse", "HEAD")
    for link, target in links:
        symlink(repo, link, target)
    head = commit_change(repo, {**files, "tests/test_d.py": test_text})
    ctx = VerifyContext(
        repo, tmp_path / "runs", python=sys.executable, base_commit=base_commit if base else None
    )
    (run,) = run_verifiers(ctx, head, (VerifierSpec("d", ("tests/test_d.py",)),), "r1")
    return run, base_commit, head


def assert_refused(run):
    """The run is not a pass; where the audit event exists the refusal is named and recorded."""
    assert not run.observation.passed and not run.ran, run.why
    if EVENT:
        assert run.launch_refused and "LAUNCH_REFUSED" in run.why, (run.why, run.launch_refused)

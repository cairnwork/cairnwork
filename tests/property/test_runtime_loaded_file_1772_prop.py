"""#1772 (#1769 step 2) as a property. A base file the test commit changes and that the base run
showed loaded, as a plugin module's file or as (or around) a sys.path entry, refuses the commit
as TEST_COMMIT_CONFTEST_STATIC, whatever its name or extension. The same change is accepted when
the run shows only other files. The entry is the public ``check_with_base``; the base is a real
git commit and only the pytest run's record is faked."""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import base_fixture_names
from cairnwork.deferred_overlay import TestCommitRejected

_WORD = st.from_regex(r"[a-z]{1,6}", fullmatch=True)
_DIR = st.sampled_from(["data", "lib/deep", "vendor"])
# a plugin file is python; a sys.path entry is an archive under any extension
_KINDS = st.sampled_from(["plugin", "sys_path", "inside sys_path"])
_SUFFIX = st.sampled_from([".zip", ".egg", ".bin", ""])


def _git(repo: Path, *args: str) -> str:
    config = ("-c", "user.name=t", "-c", "user.email=t@t", "-c", "commit.gpgsign=false")
    argv = ["git", "-C", str(repo), *config, *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def _check(changed: str, loaded: str, kind: str) -> str:
    """``check_with_base`` for a commit that edits ``changed``, when the base run shows ``loaded``
    as ``kind``: "accepted", or the code of the refusal."""
    with tempfile.TemporaryDirectory() as made:
        repo = Path(made).resolve() / "co"
        for path in ("tests/test_a.py", changed, f"other/{Path(changed).name}"):
            (repo / path).parent.mkdir(parents=True, exist_ok=True)
            (repo / path).write_text("x = 1\n")
        _git(repo, "init", "-q")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / changed).write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "test")
        head = _git(repo, "rev-parse", "HEAD")
        task = SimpleNamespace(repo=repo, base_commit=base, test_commit=head, test_roots=("tests",))
        entry = str(repo / loaded)
        plugins = (("plug", entry),) if kind == "plugin" else ()
        paths = () if kind == "plugin" else (entry + ("/pkg" if kind == "inside sys_path" else ""),)
        record = SimpleNamespace(  # CollectedRecord's fields as the caller of the run fills them
            names=frozenset(), plugins=plugins, sys_path=paths, sys_path_finish=(),
            root=str(repo), real=(), loaded_start=None, loaded_finish=None,
        )  # fmt: skip
        run = SimpleNamespace(collect_record=record, fixture_names=frozenset())
        ctx = SimpleNamespace(account=None)
        with mock.patch.object(base_fixture_names, "run_verifiers", lambda *_a, **_k: (run,)):
            try:
                base_fixture_names.check_with_base(ctx, task, (changed,), "run")
            except TestCommitRejected as exc:
                return exc.code
        return "accepted"


@given(_DIR, _WORD, _SUFFIX, _KINDS)
@example("data", "lib", ".zip", "sys_path")  # the bug: an archive on sys.path read as mere data
@example("data", "lib", ".bin", "inside sys_path")
@example("vendor", "plug", "", "plugin")
def test_a_changed_file_the_base_run_loaded_is_refused(folder, stem, suffix, kind):
    changed = f"{folder}/{stem}{'.py' if kind == 'plugin' else suffix}"
    got = _check(changed, changed, kind)
    assert got == "TEST_COMMIT_CONFTEST_STATIC", f"{kind} {changed}: {got}"


@given(_DIR, _WORD, _SUFFIX, _KINDS)
@example("data", "lib", ".zip", "sys_path")
def test_a_changed_file_the_base_run_did_not_load_is_accepted(folder, stem, suffix, kind):
    changed = f"{folder}/{stem}{'.py' if kind == 'plugin' else suffix}"
    got = _check(changed, f"other/{Path(changed).name}", kind)
    assert got == "accepted", f"{kind} {changed}: {got}"

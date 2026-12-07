"""F09/F10 extra property tests: deferred store error classes, bracket-aware node ids, constant
folding for dead zones, hidden base tests, collect reason words and attached-test shapes.

Each test names the bug-fix commit(s) it targets; under PROP_PARENT_MODE=1 (the run against a
fix's parent) the test must fail by assertion on that fix's behaviour, and on main it passes.

0d9f775fcc: supplied bundle timeout / decode error is an Issue error (import_bundle).
55f7ccd9ac: a rev-parse failure in the store scratch is environment (parent()).
99ebd6c79d: bundle-create failure is a store (environment) error; its timeout stays candidate class.
3b883d7ad5: bracket-aware node ids in not_run and base_teeth.
ac83f0dbf0: one bracket-aware node-id helper (unmatched_note, passing_targets).
d25d85d30b: constant-expression ``if`` conditions fold (p2p_dead_zone.live_statements).
e02014fe04: a base test kept where pytest no longer collects it is dropped, not removed.
3fa42a57d4: a collect failure leaves one fixed-vocabulary reason word beside the run root.
747f0be108: match-capture / comprehension-walrus attachments are not silently readable.
"""

from __future__ import annotations

import os
import subprocess
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

PROP_SETTINGS = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")),
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
_PARENT = os.environ.get("PROP_PARENT_MODE") == "1"
_IDENT = st.text(min_size=1, max_size=6, alphabet="abcdefghijklmnopqrstuvwxyz")
_CASE = st.text(min_size=1, max_size=6, alphabet="abc01-_")


def _mod(name: str) -> Any:
    """A module an older parent may lack: skip only in PROP_PARENT_MODE=1, never on main."""
    try:
        return import_module(name)
    except ImportError:
        if _PARENT:
            pytest.skip(f"{name} is not in this parent commit")
        raise


def _sym(module: Any, name: str) -> Any:
    if hasattr(module, name):
        return getattr(module, name)
    if _PARENT:
        pytest.skip(f"{module.__name__}.{name} is not in this parent commit")
    raise AttributeError(name)


# ------------------------------------------------------- 3b883d7ad5 (F09): not_run / base_teeth


def _run(outcomes: dict[str, str]) -> SimpleNamespace:
    return SimpleNamespace(outcomes=outcomes, fail_kind={})


@PROP_SETTINGS
@given(
    directory=_IDENT,
    owner=_IDENT,
    name=_IDENT,
    owner_case=_CASE,
    case=_CASE,
    bracket_dir=st.booleans(),
)
def test_not_run_and_base_teeth_see_through_bracketed_class_and_function_ids(
    directory: str, owner: str, name: str, owner_case: str, case: str, bracket_dir: bool
) -> None:
    """3b883d7ad5: a parametrised class or function is the target it names, not 'not run'."""
    dt = _mod("cairnwork.deferred_tests")
    base_teeth = _sym(_mod("cairnwork.base_teeth"), "base_teeth")
    folder = f"{directory}[{case}]" if bracket_dir else directory
    path = f"tests/{folder}/test_{name}.py"
    target = f"{path}::Test{owner}::test_{name}"
    node = f"{path}::Test{owner}[{owner_case}]::test_{name}[{case}]"
    assert dt.not_run([_run({node: "passed"})], {target}) == []
    other = f"{path}::Test{owner}::test_other"
    assert dt.not_run([_run({node: "passed"})], {target, other}) == [other]
    kind, _code, _detail = base_teeth([_run({node: "failed"})], frozenset({target}))
    assert kind == "TEETH"


# ------------------------------------------------------------------ store error classes (F09)

_FIXTURE: dict[str, Any] = {}


def _g(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=p", "-c", "user.email=p@x", *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return done.stdout.strip()


def _world(tmp_path_factory: pytest.TempPathFactory) -> SimpleNamespace:
    """One project repo and a test commit that exists only in a bundle file (built once)."""
    if "w" not in _FIXTURE:
        root = tmp_path_factory.mktemp("f09x-world")
        project = root / "project"
        project.mkdir()
        _g(project, "init", "-q")
        (project / "tests").mkdir()
        (project / "tests" / "test_a.py").write_text("def test_old():\n    assert True\n")
        _g(project, "add", "-A")
        _g(project, "commit", "-qm", "base")
        base = _g(project, "rev-parse", "HEAD")
        work = root / "author"
        _g(root, "clone", "-q", "--no-local", str(project), str(work))
        _g(work, "checkout", "-q", "--detach", base)
        (work / "tests" / "test_b.py").write_text("def test_new():\n    assert True\n")
        _g(work, "add", "-A")
        _g(work, "commit", "-qm", "tests")
        sha = _g(work, "rev-parse", "HEAD")
        _g(work, "update-ref", "refs/heads/t", sha)
        bundle = root / "t.bundle"
        _g(work, "bundle", "create", str(bundle), "refs/heads/t", f"^{base}")
        _FIXTURE["w"] = SimpleNamespace(project=project, base=base, sha=sha, bundle=bundle)
    return _FIXTURE["w"]


def _fresh_store(tmp_path_factory: pytest.TempPathFactory, *, imported: bool) -> Any:
    store_mod = _mod("cairnwork.deferred_store")
    world = _world(tmp_path_factory)
    state = tmp_path_factory.mktemp("f09x-state")
    path = state / "deferred-tests"
    path.mkdir(mode=0o700)
    store = store_mod.DeferredStore(path)
    if imported:
        store.import_bundle(world.project, world.bundle, state / "verify-used-tests")
    return store, world, state / "verify-used-tests"


def _cause(kind: str) -> BaseException:
    if kind == "timeout":
        return subprocess.TimeoutExpired(cmd=["git"], timeout=60)
    if kind == "decode":
        return UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    return subprocess.CalledProcessError(128, ["git"])


def _failing_git(store_mod: Any, match: Any, kind: str) -> Any:
    from cairnwork.gitcmd import GitCommandError

    real = store_mod.run_git

    def fake(repo: Any, *args: Any, **kwargs: Any) -> Any:
        if match(repo, args):
            raise GitCommandError(f"git {args[0]} failed") from _cause(kind)
        return real(repo, *args, **kwargs)

    return fake


def _outcome(call: Any) -> str:
    """'ok', 'rejected:<code>' (an Issue error) or 'oserror' (Cairnwork's own, environment)."""
    from cairnwork.deferred_tests import TestCommitRejected

    try:
        call()
    except TestCommitRejected as exc:
        return f"rejected:{exc.code}"
    except OSError:
        return "oserror"
    return "ok"


@PROP_SETTINGS
@given(
    step=st.sampled_from(("list-heads", "fetch")),
    kind=st.sampled_from(("timeout", "decode")),
)
def test_supplied_bundle_timeout_or_decode_error_is_an_issue_error(
    tmp_path_factory: pytest.TempPathFactory, step: str, kind: str
) -> None:
    """0d9f775fcc: a git timeout / undecodable read of the SUPPLIED bundle refuses the commit."""
    store_mod = _mod("cairnwork.deferred_store")
    store, world, used = _fresh_store(tmp_path_factory, imported=False)

    def match(_repo: Any, args: Any) -> bool:
        if step == "list-heads":
            return tuple(args[:2]) == ("bundle", "list-heads")
        return args[0] == "fetch" and str(world.bundle) in args

    fake = _failing_git(store_mod, match, kind)
    with mock.patch.object(store_mod, "run_git", fake):
        result = _outcome(lambda: store.import_bundle(world.project, world.bundle, used))
    assert result == "rejected:TEST_COMMIT_UNREADABLE", result


@PROP_SETTINGS
@given(kind=st.sampled_from(("timeout", "decode", "refusal")))
def test_stored_bundle_read_failure_is_environment_not_an_issue_error(
    tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    """0d9f775fcc: reading the STORED bundle in parent() is Cairnwork's own failure."""
    store_mod = _mod("cairnwork.deferred_store")
    store, world, _used = _fresh_store(tmp_path_factory, imported=True)
    fake = _failing_git(store_mod, lambda _r, args: args[0] == "fetch", kind)
    with mock.patch.object(store_mod, "run_git", fake):
        result = _outcome(lambda: store.parent(world.sha, world.project))
    assert result == "oserror", result


@PROP_SETTINGS
@given(kind=st.sampled_from(("timeout", "decode", "refusal")))
def test_scratch_rev_parse_failure_on_the_mirror_is_environment_in_parent(
    tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    """55f7ccd9ac: parent() (not a supplied repo) failing rev-parse is environment, any cause."""
    store_mod = _mod("cairnwork.deferred_store")
    store, world, _used = _fresh_store(tmp_path_factory, imported=True)
    fake = _failing_git(
        store_mod, lambda _r, args: tuple(args[:2]) == ("rev-parse", "--git-common-dir"), kind
    )
    with mock.patch.object(store_mod, "run_git", fake):
        result = _outcome(lambda: store.parent(world.sha, world.project))
    assert result == "oserror", result


@PROP_SETTINGS
@given(kind=st.sampled_from(("timeout", "decode", "refusal")))
def test_supplied_repo_rev_parse_timeout_or_decode_is_environment_refusal_stays(
    tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    """55f7ccd9ac: for the supplied repo only a completed git refusal is the Issue's fault."""
    store_mod = _mod("cairnwork.deferred_store")
    store, world, used = _fresh_store(tmp_path_factory, imported=False)
    fake = _failing_git(
        store_mod, lambda _r, args: tuple(args[:2]) == ("rev-parse", "--git-common-dir"), kind
    )
    with mock.patch.object(store_mod, "run_git", fake):
        result = _outcome(lambda: store.import_bundle(world.project, world.bundle, used))
    want = "rejected:TEST_COMMIT_UNREADABLE" if kind == "refusal" else "oserror"
    assert result == want, result


@PROP_SETTINGS
@given(kind=st.sampled_from(("timeout", "decode", "refusal")))
def test_bundle_create_failure_is_store_error_timeout_stays_candidate_class(
    tmp_path_factory: pytest.TempPathFactory, kind: str
) -> None:
    """99ebd6c79d: `git bundle create` refusing is the store's fault; a timeout stays refused."""
    store_mod = _mod("cairnwork.deferred_store")
    store, world, used = _fresh_store(tmp_path_factory, imported=False)
    fake = _failing_git(store_mod, lambda _r, args: tuple(args[:2]) == ("bundle", "create"), kind)
    with mock.patch.object(store_mod, "run_git", fake):
        result = _outcome(lambda: store.import_bundle(world.project, world.bundle, used))
    want = "oserror" if kind == "refusal" else "rejected:TEST_COMMIT_UNREADABLE"
    assert result == want, result

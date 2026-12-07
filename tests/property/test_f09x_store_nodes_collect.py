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

import ast
import inspect
import json
import os
import subprocess
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

import pytest
from hypothesis import HealthCheck, assume, given, settings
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


# ------------------------------------------------------------- ac83f0dbf0 (F10): node-id helper


@PROP_SETTINGS
@given(
    mark=st.text(min_size=1, max_size=4, alphabet="abc"),
    stem=_IDENT,
    other=_IDENT,
    case=_CASE,
)
def test_variant_note_needs_the_same_test_function_even_under_a_bracketed_directory(
    mark: str, stem: str, other: str, case: str
) -> None:
    """ac83f0dbf0: `d[x]/test_a.py::t[1]` and `d[x]/test_b.py::t[1]` are different functions."""
    node_ids = _mod("cairnwork.node_ids")
    note = _sym(node_ids, "PER_RUN_NOTE")
    assume(stem != other)
    folder = f"tests/d[{mark}]"
    gone = f"{folder}/test_{stem}.py::test_t[{case}]"
    elsewhere = f"{folder}/test_{other}.py::test_t[{case}x]"
    same = f"{folder}/test_{stem}.py::test_t[{case}x]"
    assert node_ids.unmatched_note({gone}, {elsewhere}) == ""
    assert node_ids.unmatched_note({gone}, {same}) == note


@PROP_SETTINGS
@given(mark=st.text(min_size=1, max_size=4, alphabet="abc"), stem=_IDENT, case=_CASE)
def test_a_changed_test_is_never_a_p2p_target_under_a_bracketed_directory(
    mark: str, stem: str, case: str
) -> None:
    """ac83f0dbf0: passing_targets keys on the whole function id, brackets in the path or not."""
    nodes = _mod("cairnwork.p2p_nodes")
    path = f"tests/d[{mark}]/test_{stem}.py"
    outcomes = {f"{path}::test_changed[{case}]": "passed"}
    changed = frozenset({f"{path}::test_changed"})
    targets, bound, left = nodes.passing_targets(outcomes, frozenset(), changed)
    assert targets == () and bound == () and left == 1


# ---------------------------------------------------------------- d25d85d30b (F10): dead zone

_LEAF = st.one_of(
    st.integers(min_value=0, max_value=9).map(repr),
    st.sampled_from(("True", "False", "None", "'a'", "''")),
)
_EXPR = st.recursive(
    _LEAF,
    lambda inner: st.one_of(
        inner.map(lambda e: f"(not {e})"),
        st.tuples(inner, st.sampled_from(("==", "!=", "<", ">=", "and", "or")), inner).map(
            lambda t: f"({t[0]} {t[1]} {t[2]})"
        ),
        st.tuples(st.integers(0, 5), st.sampled_from(("+", "-", "*")), st.integers(0, 5)).map(
            lambda t: f"({t[0]} {t[1]} {t[2]})"
        ),
    ),
    max_leaves=6,
)


@PROP_SETTINGS
@given(expr=_EXPR)
def test_constant_if_conditions_keep_only_the_live_branch(expr: str) -> None:
    """d25d85d30b: `if <literal expression>` folds to the branch Python would run."""
    dead = _mod("cairnwork.p2p_dead_zone")
    try:
        truth = bool(eval(expr, {"__builtins__": {}}, {}))  # noqa: S307 - literals built above
    except TypeError:
        assume(False)
        return
    tree = ast.parse(f"if {expr}:\n    live_a = 1\nelse:\n    live_b = 2\n")
    got = dead.live_statements(tree.body)
    want = "live_a = 1" if truth else "live_b = 2"
    assert [ast.unparse(stmt) for stmt in got] == [want], (expr, truth)


# ----------------------------------------------------------- e02014fe04 (F10): hidden base test

_HIDDEN = {
    "owner-shadowed": (
        "class TestA:\n    def test_x(self):\n        assert True\n"
        "    def test_keep(self):\n        assert True\n",
        "class TestA:\n    def test_x(self):\n        assert True\n"
        "    def test_keep(self):\n        assert True\n"
        "class TestA:\n    def test_keep(self):\n        assert True\n",
        ("t.py::TestA::test_x", "t.py::TestA::test_keep"),
        ("t.py::TestA::test_keep",),
        "t.py::TestA::test_x",
    ),
    "moved-into-uncollected-class": (
        "class TestA:\n    def test_x(self):\n        assert True\n"
        "    def test_keep(self):\n        assert True\n",
        "class Hidden:\n    def test_x(self):\n        assert True\n"
        "class TestA:\n    def test_keep(self):\n        assert True\n",
        ("t.py::TestA::test_x", "t.py::TestA::test_keep"),
        ("t.py::TestA::test_keep",),
        "t.py::TestA::test_x",
    ),
    "module-test-moved-into-uncollected-class": (
        "def test_x():\n    assert True\ndef test_keep():\n    assert True\n",
        "class _Hold:\n    def test_x(self):\n        assert True\n"
        "def test_keep():\n    assert True\n",
        ("t.py::test_x", "t.py::test_keep"),
        ("t.py::test_keep",),
        "t.py::test_x",
    ),
}


@PROP_SETTINGS
@given(shape=st.sampled_from(sorted(_HIDDEN)), tag=st.sampled_from(("", "2", "_b")))
def test_a_base_test_hidden_not_deleted_is_dropped_never_removed(shape: str, tag: str) -> None:
    """e02014fe04: the code is still in the file but pytest no longer collects it: refused."""
    collect = _mod("cairnwork.p2p_collect")
    base, test, base_ids, test_ids, gone = _HIDDEN[shape]

    def rename(text: str) -> str:
        return text.replace("test_x", f"test_x{tag}") if tag else text

    base, test, gone = rename(base), rename(test), rename(gone)
    base_ids, test_ids = tuple(map(rename, base_ids)), tuple(map(rename, test_ids))
    kwargs: dict[str, Any] = {}
    params = inspect.signature(collect.classify).parameters
    if "exposed" in params:
        kwargs["exposed"] = ()
    if "changed_test_files" in params:
        kwargs["changed_test_files"] = ["t.py"]
    side = collect.classify(
        set(base_ids), set(test_ids), {"t.py"}, lambda p: test, lambda p: base, **kwargs
    )
    assert gone in side.dropped and gone not in side.removed, (side.removed, side.dropped)


# ------------------------------------------------------------- 3fa42a57d4 (F09): reason words


@PROP_SETTINGS
@given(mode=st.sampled_from(("raises", "no-run")), name=_IDENT)
def test_collect_failure_leaves_one_fixed_reason_word_beside_the_run_root(
    tmp_path_factory: pytest.TempPathFactory, mode: str, name: str
) -> None:
    """3fa42a57d4: the refusal records one word from a fixed set and the file count."""
    dc = _mod("cairnwork.deferred_collected")
    reader = _mod("cairnwork.collect_reader")
    tests = _mod("cairnwork.deferred_tests")
    run_dir = tmp_path_factory.mktemp("f09x-run") / "run"
    run_dir.mkdir()
    ctx = SimpleNamespace(run_root=run_dir)
    path = f"tests/test_{name}.py"
    base_ids = (f"{path}::test_base",)

    def run_verifiers(_ctx: Any, commit: str, _specs: Any, _run_id: str) -> list[Any]:
        if commit == "candidate" and mode == "raises":
            raise RuntimeError(f"secret-{name}")
        if commit == "candidate":
            return []
        return [SimpleNamespace(log_path="/nonexistent/collect/log")]

    task = SimpleNamespace(base_commit="base", test_commit="candidate")
    with (
        mock.patch.object(dc, "_exists", lambda t, f: True),
        mock.patch.object(dc, "run_verifiers", run_verifiers),
        mock.patch.object(dc, "read_collected", lambda _r: reader.Collected(ids=base_ids)),
        pytest.raises(tests.TestCommitRejected, match="DEFERRED_TESTS_COLLECT_FAILED"),
    ):
        dc.check(ctx, task, (path,), (), "property")
    record = run_dir.parent / "collect-reasons.jsonl"
    assert record.is_file(), "no verifier-side reason record was written"
    rows = [json.loads(line) for line in record.read_text().splitlines()]
    assert len(rows) == 1 and rows[0]["files"] == 1
    words = _mod("cairnwork.collect_reason").REASON_WORDS
    assert rows[0]["word"] in words and f"secret-{name}" not in record.read_text()


# ---------------------------------------------------------- 747f0be108 (F09): attached shapes

_ATTACHED = {
    "match-capture": (
        "def helper_{n}():\n    assert 1\n\n\nmatch helper_{n}:\n    case test_{n}:\n        pass\n"
    ),
    "walrus-in-iter": (
        "def helper_{n}():\n    assert 1\n\n\nvalues = [0 for _ in [(test_{n} := helper_{n})]]\n"
    ),
    "walrus-in-if": (
        "def helper_{n}():\n    assert 1\n\n\n"
        "values = [0 for _ in range(1) if (test_{n} := helper_{n})]\n"
    ),
    "builtin-escape": (
        "import builtins\n\n\ndef helper_{n}():\n    assert 1\n\n\n"
        "test_{n} = builtins.getattr(__import__('sys').modules[__name__], 'helper_{n}')\n"
    ),
}


@PROP_SETTINGS
@given(name=_IDENT, shape=st.sampled_from(sorted(_ATTACHED)))
def test_hidden_attachment_shapes_are_seen_as_attachments_not_ignored(
    name: str, shape: str
) -> None:
    """747f0be108: a test attached through match / comprehension walrus / builtin escape is seen."""
    attached_mod = _mod("cairnwork.deferred_attached")
    tree = ast.parse(_ATTACHED[shape].format(n=name))
    found, blind = attached_mod.attached(tree)
    assert found or blind, f"{shape} attaches test_{name} but the reader saw nothing"
    clean = ast.parse(f"def helper_{name}():\n    assert 1\n\n\ndef test_{name}():\n    assert 1\n")
    assert attached_mod.attached(clean) == (frozenset(), False)

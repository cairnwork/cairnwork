"""F10 property tests: P2P base-test collection and node ids (cairnwork#2122 batch family).

Bug-fix commit C: the test RED on C^ (PROP_PARENT_MODE=1) and green on main.
9734a16c9f: base_collection_mismatch_is_refused;
7283d3a3e1: nested_pytest_naming_config_is_refused;
e25515d962: hidden_probe_log_tail_is_withheld; bcd5c90b7d: node_id_file_and_function_boundaries;
daf6f4824c: checkout_path_parameter_ids_normalise;
7842746e5c: incomplete_or_unclean_probe_is_unusable;
82a3176ce4: fallback_and_probe_order;
b0a89c0253: base_listing_enforces_path_and_python_files (custom shape);
a716efecde: base_env_failure_names_missing_sandbox.
INEXPRESSIBLE (no public-entry property is red on C^): ac83f0dbf0 (parent already splits every
generated id; fix is in p2p_nodes/p2p_conftest), d25d85d30b and e02014fe04 (classify passes on
every constant-false form tried), edf39d9a45 (needs a real base git tree and its norecursedirs),
1905e35958 (candidate run already correct at C^), eae2b8a1cc (p2p_nodes absent at C^),
804abdf276 (run_plan/P2PPlan signatures differ), 289044653e (cairnwork.p2p is created by the fix),
0527528831 (docstring and doc follow-up only, no behaviour change).
"""

from __future__ import annotations

import itertools
import os
from importlib import import_module
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

_MAX_EXAMPLES = int(os.environ.get("PROP_MAX_EXAMPLES", "25"))
_PROPERTY_SETTINGS = settings(
    max_examples=_MAX_EXAMPLES,
    deadline=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture],
)


def _set(monkeypatch: pytest.MonkeyPatch, target: Any, name: str, value: Any) -> None:
    monkeypatch.setattr(target, name, value, raising=False)


def _optional_parity() -> Any:
    """cairnwork.collect_parity; only a historical parent may lack it (PROP_PARENT_MODE=1)."""
    try:
        return import_module("cairnwork.collect_parity")
    except ModuleNotFoundError as error:
        if os.environ.get("PROP_PARENT_MODE") != "1" or error.name != "cairnwork.collect_parity":
            raise
        return None


_SEQ = itertools.count()
_IDENT = st.from_regex(r"[A-Za-z_][A-Za-z0-9_]{0,8}", fullmatch=True)
_PATH_WORD = st.text(alphabet="abcXYZ012_-", min_size=1, max_size=7)
_PARAM = st.text(alphabet="abcXYZ012_-::[].py", min_size=0, max_size=12)


@_PROPERTY_SETTINGS
@example(directory="d.py::x/y", bracket="", stem="s", scopes=[], name="t", case="", dotpy="")
@example(directory="d", bracket="a.py::b", stem="s", scopes=[], name="1x", case="", dotpy="")
@example(directory="d", bracket="a::b", stem="s", scopes=["C"], name="t", case="p.py::q", dotpy="")
@given(
    directory=_PATH_WORD,
    bracket=_PARAM,
    stem=_IDENT,
    scopes=st.lists(_IDENT, max_size=3),
    name=_IDENT,
    case=_PARAM,
    dotpy=st.sampled_from(("", ".py", ".pyc")),
)
def test_f10_node_id_file_and_function_boundaries(
    directory: str, bracket: str, stem: str, scopes: list[str], name: str, case: str, dotpy: str
) -> None:
    from cairnwork import p2p_collect

    if os.environ.get("PROP_PARENT_MODE") == "1" and not hasattr(p2p_collect, "_file"):
        pytest.skip("historical parent lacks P2P node-id helpers")
    file_part, function_part = p2p_collect._file, p2p_collect._function
    directory += dotpy
    path = f"tests/{directory}[{bracket}]/test_{stem}.py"
    names, nodeid = [*scopes, name], path
    nodeid = f"{nodeid}::{'::'.join(names)}[{case}]"
    assert file_part(nodeid) == path and function_part(nodeid) == f"{path}::{'::'.join(names)}"


_RUN_DEFAULTS: dict[str, Any] = dict(forged=False, timed_out=False, survivors=0, mutated=(),
                     report_too_big=False, log_too_big=False, recorded=True,
                     collection_finished=True, outcomes={}, collect_errors=(),
                     collect_skipped=(), teardown_errors=(), returncode=0)  # fmt: skip
_RUN_DEFAULTS["spec"] = SimpleNamespace(collect_only=True)


def _run_record(log_path: Path, collected: tuple[str, ...]) -> SimpleNamespace:
    return SimpleNamespace(log_path=str(log_path), collected=collected, **_RUN_DEFAULTS)


@_PROPERTY_SETTINGS
@given(extra_count=st.integers(min_value=1, max_value=6))
def test_f10_base_collection_mismatch_is_refused(
    extra_count: int, repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from conftest import commit_change, git

    from cairnwork import p2p_collect
    from cairnwork.deferred_tests import BaseUncomparable

    selected = ("tests/test_selected.py",)
    collected = (f"{selected[0]}::test_kept",)
    collected_result = SimpleNamespace(
        ids=frozenset(collected), exposed=(), unusable="", error_files=(), skipped_files=()
    )
    paths = [*selected, *(f"tests/test_extra_{i}.py" for i in range(extra_count))]
    commit_change(
        repo,
        {
            **{path: "def test_kept(): pass\n" for path in paths},
            "README.f10": f"{extra_count}-{next(_SEQ)}",
        },
    )
    base = git(repo, "rev-parse", "HEAD")
    task = SimpleNamespace(repo=repo, base_commit=base, test_commit=base, test_roots=("tests",))
    log_dir = repo / ".logs"
    log_dir.mkdir(exist_ok=True)
    run = _run_record(log_dir / "collect.log", collected)
    parity = _optional_parity()
    if parity is not None:
        _set(monkeypatch, parity, "run_verifiers", lambda *a, **k: (run,))
    _set(monkeypatch, p2p_collect, "_present", lambda *_a: selected)
    _set(monkeypatch, p2p_collect, "_collect", lambda *_a: collected_result)
    _set(
        monkeypatch,
        p2p_collect,
        "classify",
        lambda a, b, *_x, **_k: SimpleNamespace(
            base_ids=frozenset(a), test_ids=frozenset(b), removed=frozenset(), dropped=frozenset()
        ),
    )
    with pytest.raises(BaseUncomparable) as caught:
        p2p_collect.collected_side(
            task, selected, {collected[0]: "passed"}, (), object(), 1, "attempt"
        )
    assert caught.value.comparison.code == "P2P_BASE_FILES_UNCOLLECTED"


@_PROPERTY_SETTINGS
@given(key=st.sampled_from(("python_files", "python_classes", "python_functions")))
def test_f10_nested_pytest_naming_config_is_refused(key: str) -> None:
    p2p: Any = import_module("cairnwork.p2p")
    from cairnwork import p2p_links
    from cairnwork.deferred_tests import BaseUncomparable

    tree = (
        b"100644 blob config-id\ttests/pkg/pytest.ini\0"
        + b"100644 blob test-id\ttests/test_sample.py"
    )
    config = f"[pytest]\n{key} = altered_test_pattern\n"
    task = SimpleNamespace(repo=Path("."), base_commit="base", test_roots=("tests",))

    # a historical parent has no parity module: only p2p_links reads the tree
    collect_parity = _optional_parity() or SimpleNamespace(run_git_bytes=None, run_git=None)
    with (
        patch.object(p2p, "test_file_rule", return_value=lambda _path: True),
        patch.object(
            p2p, "test_target", return_value=SimpleNamespace(fullmatch=lambda _path: True)
        ),
        patch.object(p2p_links, "run_git_bytes", return_value=tree),
        patch.object(collect_parity, "run_git_bytes", return_value=tree, create=True),
        patch.object(collect_parity, "run_git", return_value=config, create=True),
    ):
        with pytest.raises(BaseUncomparable) as raised:
            p2p._base_tests(task, frozenset())
    assert raised.value.comparison.code == "P2P_BASE_NESTED_NAMING"


@_PROPERTY_SETTINGS
@given(canary=st.text(alphabet="z", min_size=1, max_size=12))
def test_f10_hidden_probe_log_tail_is_withheld(
    canary: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    p2p: Any = import_module("cairnwork.p2p")

    task = SimpleNamespace(base_commit="base", test_commit="tests", attempt_id="a")
    result = SimpleNamespace(attempt_id="a", logs=[])
    log_dir = tmp_path / "log"
    log_dir.mkdir()
    record = _run_record(log_dir / "run.log", ("x",))
    record.returncode, record.outcomes = 2, {"x": "failed"}
    _set(monkeypatch, p2p, "run_verifiers", lambda *a, **k: (record,))
    _set(monkeypatch, p2p, "probe_log_tail", lambda _path: canary)
    outcomes, reason = p2p._probe(task, ("tests/test_x.py",), result, object(), 1)
    assert outcomes is None and reason == "base-probe-failed"
    assert "tail withheld" in result.logs[0] and canary not in result.logs[0]


@_PROPERTY_SETTINGS
@given(suffix=_PATH_WORD, parameter=_PARAM)
def test_f10_checkout_path_parameter_ids_normalise(
    suffix: str, parameter: str, tmp_path: Path
) -> None:
    import inspect

    verifiers: Any = import_module("cairnwork.verifiers")
    from cairnwork.verdict_record import Verdict

    root = str(tmp_path / suffix / "checkout")
    node = f"t.py::test_x[{root}/{parameter}]"
    channel = SimpleNamespace(read=lambda: Verdict(True, {node: "passed"}))
    reader = verifiers._read_verdict
    args = (channel, None, None, ())
    result = (
        reader(*args, Path(root))
        if "checkout" in inspect.signature(reader).parameters
        else reader(*args)
    )
    verdict = result[0] if isinstance(result, tuple) else result
    assert tuple(verdict.outcomes) == (f"t.py::test_x[<cw-checkout>/{parameter}]",)


def _base_listing(monkeypatch: pytest.MonkeyPatch, paths: tuple[str, ...]):
    p2p: Any = import_module("cairnwork.p2p")

    _set(
        monkeypatch,
        p2p,
        "test_target",
        lambda _roots: SimpleNamespace(
            fullmatch=lambda p: ".cache/" not in p and "pkg.v1/" not in p
        ),
    )
    _set(monkeypatch, p2p, "test_file_rule", lambda *_a: lambda p: p.endswith(".py"))
    raw = b"\0".join(path.encode() for path in paths)
    _set(monkeypatch, p2p, "base_tree", lambda *_a, **_k: (raw, []))
    _set(monkeypatch, p2p, "run_git", lambda *_a, **_k: raw.decode())
    return p2p


@_PROPERTY_SETTINGS
@given(name=_IDENT, shape=st.sampled_from(("cache", "dotted", "custom")))
def test_f10_base_listing_enforces_path_and_python_files(
    name: str, shape: str, monkeypatch
) -> None:
    p2p: Any = import_module("cairnwork.p2p")
    from cairnwork.deferred_tests import BaseUncomparable

    task = SimpleNamespace(repo=Path("."), base_commit="base", test_roots=("tests",))
    if shape == "custom":
        p2p = _base_listing(monkeypatch, (f"tests/{name}.case",))
        _set(monkeypatch, p2p, "test_file_rule", lambda *_a: lambda path: path.endswith(".case"))
        assert p2p._base_tests(task, frozenset()) == (f"tests/{name}.case",)
        return
    directory = "pkg.v1" if shape == "dotted" else ".cache"
    p2p = _base_listing(monkeypatch, (f"tests/{directory}/test_{name}.py",))
    with pytest.raises(BaseUncomparable) as caught:
        p2p._base_tests(task, frozenset())
    assert caught.value.comparison.code == "P2P_BASE_UNTARGETABLE"


@_PROPERTY_SETTINGS
@given(node=_IDENT, survivor=st.booleans())
def test_f10_incomplete_or_unclean_probe_is_unusable(
    node: str, survivor: bool, monkeypatch, tmp_path: Path
) -> None:
    p2p: Any = import_module("cairnwork.p2p")

    log_dir = tmp_path / "log"
    log_dir.mkdir()
    collected = ("t.py::t",) if survivor else (node, "t.py::other")
    run = _run_record(log_dir / "run.log", collected)
    run.survivors = int(survivor)
    run.outcomes = {"t.py::t": "passed"} if survivor else {node: "passed"}
    _set(monkeypatch, p2p, "run_verifiers", lambda *a, **k: (run,))
    result = SimpleNamespace(attempt_id="a", logs=[])
    outcomes, why = p2p._probe(
        SimpleNamespace(base_commit="b", test_commit=""), ("tests/test_x.py",), result, object(), 1
    )
    assert outcomes is None and why == (
        "base-probe-survivors" if survivor else "base-probe-incomplete"
    )


@_PROPERTY_SETTINGS
@given(stem=_IDENT, names=st.lists(_IDENT, min_size=2, max_size=6, unique=True))
def test_f10_fallback_and_probe_order(stem: str, names: list[str], monkeypatch) -> None:
    p2p: Any = import_module("cairnwork.p2p")
    from cairnwork.p2p_nodes import passing_targets

    outcomes = {f"tests/test_{name}.py::test_ok": "passed" for name in names}
    targets, nodes, _ = passing_targets(outcomes)
    assert targets == tuple(f"tests/test_{name}.py" for name in names) and nodes == tuple(outcomes)
    existing = (f"tests/unit/test_{stem}.py",)
    task = SimpleNamespace(
        allowed_files=("src/cairnwork/remote.py",),
        test_roots=("tests",),
        test_commit="",
        repo=Path("."),
        base_commit="base",
    )
    stubs = {
        "_base_tests": lambda *_a, **_k: existing,
        "conftest_files": lambda *_a: (),
        "name_rule": lambda *_a: None,
        "test_file_rule": lambda *_a: lambda _p: True,
        "_probe": lambda _t, files, *_a, **_k: ({f"{files[0]}::test_ok": "passed"}, ""),
        "collected_side": lambda *_a: SimpleNamespace(
            changed_files=frozenset(), changed=frozenset(), note=lambda: {}
        ),
        "check_overlay": lambda *_a: None,
    }
    for name, stub in stubs.items():
        _set(monkeypatch, p2p, name, stub)
    plan = p2p.plan_p2p(
        task, (), (), "module-dir", 10, SimpleNamespace(attempt_id="a", logs=[]), object()
    )
    assert (
        plan.spec is not None
        and plan.spec.targets == existing
        and plan.rule["fallback"] == "all-base-tests"
    )


@_PROPERTY_SETTINGS
@given(available=st.booleans())
def test_f10_base_env_failure_names_missing_sandbox(available: bool, monkeypatch, tmp_path) -> None:
    import inspect

    import cairnwork_sandbox

    p2p: Any = import_module("cairnwork.p2p")
    from cairnwork.deferred_tests import BaseUncomparable

    task = SimpleNamespace(
        p2p_mode="whole-suite",
        test_commit="hidden",
        test_roots=("tests",),
        allowed_files=("src/cairnwork/mod.py",),
        repo=tmp_path,
        base_commit="base",
        import_paths=(),
        p2p_budget=1,
    )
    ctx = SimpleNamespace(run_root=tmp_path, python=None, account=None)
    _set(monkeypatch, p2p, "_base_tests", lambda *_a, **_k: ("tests/test_x.py",))
    _set(monkeypatch, p2p, "name_rule", lambda *_a: None)
    _set(monkeypatch, p2p, "_env_fingerprint", lambda _p: None)
    _set(monkeypatch, p2p, "_probe", lambda *_a, **_k: (None, "base-probe-failed"))
    _set(monkeypatch, cairnwork_sandbox, "select", lambda: object() if available else None)
    with pytest.raises(BaseUncomparable) as caught:
        done = SimpleNamespace(attempt_id="a", logs=[])
        if "verifying" in inspect.signature(p2p.base_env_check).parameters:
            p2p.base_env_check(task, tmp_path, done, (SimpleNamespace(python=None, user=""), None))
        else:
            p2p.base_env_check(task, done, ctx)
    assert caught.value.comparison.code == "BASE_ENV_FAILED"
    assert ("no-sandbox" in str(caught.value)) is (not available)

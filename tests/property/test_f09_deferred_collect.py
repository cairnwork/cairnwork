"""F09 — pytest 收集到、靜態讀取端看不到的新測試必須拒絕；無法確認收集結果時 fail closed。

來源：3fa42a57d4396a83c2b32ab3755b54df1ffd6d8a (PR #2052, Issue #1792)；
1ac9a3f583 (PR #1670, Issue #974)；0d9f775fcc (PR #1195, Issue #1187)；
747f0be108 (PR #1199, Issue #1194)；5aa2a151e8 (PR #1025, Issue #994)。
"""

import contextlib
import importlib
import os
import subprocess
from types import SimpleNamespace
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

import cairnwork.deferred_tests as dt

PROP_SETTINGS = settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None)


def _need(name):
    """Import a module that older parents lack. Skips only in PROP_PARENT_MODE=1 (the run against
    a bug-fix commit's parent); on main a missing module is an error, never a silent skip."""
    try:
        return importlib.import_module(name)
    except ImportError:
        if os.environ.get("PROP_PARENT_MODE") == "1":
            pytest.skip(f"{name} is not in this parent commit")
        raise


def _entry(module, name):
    """A public entry the parent may lack: skip only in PROP_PARENT_MODE=1, else fail loudly."""
    if hasattr(module, name):
        return getattr(module, name)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module.__name__}.{name} is not in this parent commit")
    raise AttributeError(name)


def _collected():
    return _need("cairnwork.deferred_collected"), _need("cairnwork.collect_reader")


def _patched(collect):
    deferred_collected = _need("cairnwork.deferred_collected")
    stack = contextlib.ExitStack()
    stack.enter_context(mock.patch.object(deferred_collected, "_exists", lambda task, file: True))
    stack.enter_context(mock.patch.object(deferred_collected, "_collect_all", collect))
    return stack


@PROP_SETTINGS
@given(
    names=st.lists(
        st.text(min_size=1, max_size=10, alphabet="abcdefghijklmnopqrstuvwxyz"),
        min_size=1,
        max_size=8,
    )
)
def test_collect_reader_returns_sorted_unique_ids_for_a_clean_record(names):
    reader = _need("cairnwork.collect_reader")
    VerifierSpec = _need("cairnwork.verifier_spec").VerifierSpec
    target = "tests/test_generated.py"
    nodeids = tuple(f"{target}::test_{name}" for name in names)
    run = SimpleNamespace(
        spec=VerifierSpec("property", (target,), collect_only=True),
        returncode=0,
        forged=(),
        timed_out=False,
        survivors=0,
        mutated=(),
        report_too_big=False,
        log_too_big=False,
        recorded=True,
        outcomes={},
        collected=nodeids,
        collect_errors=(),
        collect_skipped=(),
        collection_finished=True,
        uncollected_exposed=None,
    )

    assert reader.read_collected(run).ids == tuple(sorted(set(nodeids)))


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_deferred_check_rejects_any_new_collected_id_absent_from_reader(name):
    deferred_collected, collect_reader = _collected()
    Collected = collect_reader.Collected
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, commit, _paths, _run_id):
        return Collected(ids=() if commit == "base" else (nodeid,))

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect), pytest.raises(dt.TestCommitRejected, match="DEFERRED_TESTS_UNREADABLE"):
        deferred_collected.check(None, task, (path,), (), "property")


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_deferred_check_accepts_generated_ids_already_in_reader(name):
    deferred_collected, collect_reader = _collected()
    Collected = collect_reader.Collected
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, commit, _paths, _run_id):
        return Collected(ids=() if commit == "base" else (nodeid,))

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect):
        deferred_collected.check(None, task, (path,), (nodeid,), "property")  # must not refuse


# Each mode drives a different real failure path of ``_collect`` (the layer below
# ``_collect_all``): run_verifiers raising, no run record, or a record the reader calls unusable
# for a stated reason. Limit: the verifier subprocess itself is not run; its outcomes are modelled
# by what ``read_collected`` reports.
_COLLECT_FAILURES = (
    ("raises", None),
    ("no-run", None),
    ("unusable", "timeout"),
    ("unusable", "crash"),
    ("unusable", "output over the cap"),
    ("unusable", "no report"),
)


@PROP_SETTINGS
@given(failure=st.sampled_from(_COLLECT_FAILURES))
def test_candidate_collect_failure_is_rejected_when_base_probe_is_readable(failure):
    deferred_collected, collect_reader = _collected()
    Collected = collect_reader.Collected
    path = "tests/test_generated.py"
    mode, reason = failure
    base_ids = (f"{path}::test_base",)

    def run_verifiers(_ctx, commit, _specs, _run_id):
        if commit == "candidate" and mode == "raises":
            raise RuntimeError("collect run crashed")
        if commit == "candidate" and mode == "no-run":
            return []
        return [SimpleNamespace(log_path="/nonexistent/collect/log")]

    def reader(_run):
        # run_verifiers hands the same stub for both commits; the reader tells them apart by
        # call order: the candidate collect is always called first in ``check``.
        calls.append(None)
        if len(calls) == 1 and mode == "unusable":
            return Collected(unusable=reason)
        return Collected(ids=base_ids)

    calls: list[None] = []
    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with (
        mock.patch.object(deferred_collected, "_exists", lambda task, file: True),
        mock.patch.object(deferred_collected, "run_verifiers", run_verifiers),
        mock.patch.object(deferred_collected, "read_collected", reader),
        pytest.raises(dt.TestCommitRejected, match="DEFERRED_TESTS_COLLECT_FAILED"),
    ):
        deferred_collected.check(None, task, (path,), (), "property")


@PROP_SETTINGS
@given(name=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz"))
def test_an_id_already_collected_on_base_but_not_in_targets_is_not_rejected(name):
    deferred_collected, collect_reader = _collected()
    Collected = collect_reader.Collected
    path = "tests/test_generated.py"
    nodeid = f"{path}::test_{name}"

    def collect(_ctx, _commit, _paths, _run_id):
        return Collected(ids=(nodeid,))  # same on base and candidate: nothing is new

    task = SimpleNamespace(base_commit="base", test_commit="candidate")

    with _patched(collect):
        deferred_collected.check(None, task, (path,), (), "property")


# ---- parent-portable entries (public names that exist before deferred_collected) ----
# ``deferred_tests.untargeted``, ``author_reason`` and ``new_tests`` exist at old parents, so these
# properties can fail there: the bug shapes are bracket-aware node ids (3b883d7ad5), fixed hints for
# hidden refusals (8c121ce817, 2fb1404e8e) and refusing a changed test the AST reader cannot see
# (5aa2a151e8, d83d7addb2, 18db7758d2).

_IDENT = st.text(min_size=1, max_size=8, alphabet="abcdefghijklmnopqrstuvwxyz")
_CASE = st.text(min_size=1, max_size=12, alphabet="abc-_:.[] 01")


@PROP_SETTINGS
@given(name=_IDENT, case=_CASE, in_class=st.booleans())
def test_a_target_naming_the_test_covers_every_parametrized_case_id(name, case, in_class):
    path = "tests/test_generated.py"
    owner = "::TestGen" if in_class else ""
    node = f"{path}{owner}::test_{name}[{case}]"
    untargeted = _entry(dt, "untargeted")
    assert untargeted((path,), [node], [f"{path}{owner}::test_{name}"]) == ()
    assert untargeted((path,), [node], [f"{path}{owner}::test_{name}x"]) == (path,)


@PROP_SETTINGS
@given(detail=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz/_.:"))
def test_hidden_refusals_show_code_count_and_a_fixed_hint_never_the_detail(detail):
    author_reason = _entry(dt, "author_reason")
    for code in ("TESTS_DO_NOT_FAIL_ON_BASE", "DEFERRED_TESTS_COLLECT_FAILED"):
        exc = dt.TestCommitRejected(code, detail)
        text = author_reason(exc, True)
        assert text.startswith(f"{code}: 1 refusal (detail withheld); "), text
        other = author_reason(dt.TestCommitRejected(code, detail + "/other"), True)
        assert other == text  # one fixed sentence per code: it cannot depend on the input
        assert author_reason(exc, False) == str(exc)


@PROP_SETTINGS
@given(detail=st.text(min_size=1, max_size=30, alphabet="abcdefghijklmnopqrstuvwxyz/_.:"))
def test_hidden_candidate_sys_path_refusal_keeps_its_text_and_adds_a_fixed_hint(detail):
    author_reason = _entry(dt, "author_reason")
    exc = _need("cairnwork.refusal_types").CandidateRejected("CANDIDATE_SYS_PATH_MUTATION", detail)
    assert author_reason(exc, True).startswith(f"{exc}; "), "hidden run lost its fixed hint"
    assert author_reason(exc, False) == str(exc)


def _git(repo, *args):
    subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True)


def _commit(repo, text):
    (repo / "tests").mkdir(exist_ok=True)
    (repo / "tests" / "test_g.py").write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "-c", "user.name=p", "-c", "user.email=p@x", "commit", "-qm", "c")
    return subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "HEAD"], check=True, capture_output=True, text=True
    ).stdout.strip()


def _repo(tmp_path_factory, base_text, test_text):
    repo = tmp_path_factory.mktemp("f09")
    _git(repo, "init", "-q")
    base = _commit(repo, base_text)
    return repo, base, _commit(repo, test_text)


_UNREADABLE_SHAPES = (
    "if-block",
    "nested-class",
    "try-block",
    "attached-setattr",
    "attached-globals",
    "attached-class-attr",
    "comprehension-walrus",
)


@PROP_SETTINGS
@given(name=_IDENT, shape=st.sampled_from(_UNREADABLE_SHAPES))
def test_a_changed_test_the_ast_reader_cannot_see_is_refused_not_ignored(
    tmp_path_factory, name, shape
):
    bodies = {
        "if-block": f"if True:\n    def test_{name}():\n        {{}}\n",
        "nested-class": (
            f"class TestOuter:\n    class TestInner:\n        def test_{name}(self):\n"
            "            {}\n"
        ),
        "attached-setattr": (
            f"import sys\n\n\ndef helper_{name}():\n    {{}}\n\n\n"
            f'setattr(sys.modules[__name__], "test_{name}", helper_{name})\n'
        ),
        "attached-globals": (
            f'def helper_{name}():\n    {{}}\n\n\nglobals()["test_{name}"] = helper_{name}\n'
        ),
        "attached-class-attr": (
            f"class TestBox:\n    pass\n\n\ndef helper_{name}():\n    {{}}\n\n\n"
            f"TestBox.test_{name} = helper_{name}\n"
        ),
        "comprehension-walrus": (
            f"def helper_{name}():\n    {{}}\n\n\n"
            f"values = [(test_{name} := helper_{name}) for _ in range(1)]\n"
        ),
        "try-block": f"try:\n    def test_{name}():\n        {{}}\nexcept Exception:\n    pass\n",
    }
    old = bodies[shape].format("assert 1" if shape != "nested-class" else "assert 1")
    new = bodies[shape].format("assert 2")
    repo, base, head = _repo(
        tmp_path_factory,
        "def test_keep():\n    assert 1\n" + old,
        "def test_keep():\n    assert 1\n" + new,
    )
    with pytest.raises(dt.TestCommitRejected, match="DEFERRED_TESTS_UNREADABLE"):
        _entry(dt, "new_tests")(repo, base, head, ("tests/test_g.py",))


@PROP_SETTINGS
@given(name=_IDENT)
def test_a_plain_new_top_level_test_is_returned_by_new_tests(tmp_path_factory, name):
    repo, base, head = _repo(
        tmp_path_factory,
        "def test_keep():\n    assert 1\n",
        f"def test_keep():\n    assert 1\n\n\ndef test_{name}():\n    assert 2\n",
    )
    assert (
        _entry(dt, "new_tests")(repo, base, head, ("tests/test_g.py",))
        == frozenset({f"tests/test_g.py::test_{name}"})
        or name == "keep"
    )

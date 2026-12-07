"""F06 extra properties: verifier ids at verify_candidate, import-path trees, verifier env, reasons.

Each property runs the public/semi-public entry that exists in the bug's parent commit and states
the fixed behaviour: 55c12b584b (#647, Core-refused verifier ids refused before anything runs),
69387b45f7 (#293, import paths must be plain directories in the git tree), 08fb4fea64 (#33, the
verifier's own interpreter leads PATH), ff6dabfd64 (#36, git trusts exactly the checkout) and
0430901b0e (#1164, a skipped test among collected tests is explained, not 'guard saw no test').
"""

from __future__ import annotations

import contextlib
import importlib
import inspect
import json
import os
import string
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest import mock

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

_NAME = st.text(alphabet=string.ascii_lowercase, min_size=1, max_size=10)


def _need(module: str) -> None:
    """Import lazily; only parent-mode absence of the target module or its package may skip."""
    try:
        importlib.import_module(module)
    except ModuleNotFoundError as exc:
        missing = exc.name
        belongs = missing == module or (missing is not None and module.startswith(f"{missing}."))
        if os.environ.get("PROP_PARENT_MODE") == "1" and belongs:
            pytest.skip(f"parent mode lacks target module {module}")
        raise


def _intake() -> Any:
    return SimpleNamespace(config=lambda: {"test_roots": ("tests",)})


@settings(max_examples=25, deadline=None)
@given(
    bad=st.one_of(
        st.just(""),
        _NAME.map(lambda v: f" {v}"),
        _NAME.map(lambda v: f"{v} "),
        _NAME.map(lambda v: f"{v}\x00"),
        _NAME.map(lambda v: v * 600),
    ),
    dup=_NAME,
)
def test_verify_candidate_refuses_core_rejected_verifier_ids_first(bad: str, dup: str) -> None:
    _need("cairnwork.verify_candidate")
    from cairnwork.pipeline import TaskRejected
    from cairnwork.verify_candidate import verify_candidate

    for verifiers in (((bad, ()),), ((dup, ()), (dup, ()))):
        refusal: BaseException | None = None
        try:
            verify_candidate(
                cast(Any, _intake()),
                repo=Path("."),
                base="0" * 40,
                candidate="1" * 40,
                allowed_files=(),
                verifiers=verifiers,
            )
        except Exception as exc:  # noqa: BLE001 - which refusal comes first is the property
            refusal = exc
        assert isinstance(refusal, TaskRejected), repr(refusal)
        assert refusal.code == "BAD_VERIFIER", repr(refusal)


def _git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return done.stdout.strip()


@settings(max_examples=25, deadline=None)
@given(leaf=_NAME, kind=st.sampled_from(["symlink", "file"]))
def test_import_path_that_is_not_a_plain_directory_is_refused(leaf: str, kind: str) -> None:
    _need("cairnwork.verify_candidate")
    from cairnwork.pipeline import TaskRejected
    from cairnwork.verify_candidate import verify_candidate

    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        (repo / "real").mkdir()
        (repo / "real" / "x.py").write_text("x = 1\n")
        name = f"lib_{leaf}"
        if kind == "symlink":
            os.symlink("real", repo / name)
        else:
            (repo / name).write_text("not a directory\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        refusal: BaseException | None = None
        try:
            verify_candidate(
                cast(Any, _intake()),
                repo=repo,
                base=base,
                candidate=base,
                allowed_files=(),
                verifiers=(("v", ("python3", "-m", "pytest", "tests/test_x.py")),),
                import_paths=(name,),
            )
        except Exception as exc:  # noqa: BLE001 - the refusal must come first
            refusal = exc
        assert isinstance(refusal, TaskRejected), repr(refusal)
        assert refusal.code == "BAD_IMPORT_PATH", repr(refusal)


@settings(max_examples=25, deadline=None)
@given(venv=_NAME, path_head=_NAME)
def test_verifier_env_has_own_interpreter_first_and_trusts_only_the_checkout(
    venv: str, path_head: str
) -> None:
    _need("cairnwork.verifiers")
    module = importlib.import_module("cairnwork.verifiers")
    try:  # main moved the primitive to verifier_exec; the bug parents still have it in verifiers
        exec_module = importlib.import_module("cairnwork.verifier_exec")
    except ModuleNotFoundError:
        exec_module = module
    if not hasattr(exec_module, "_execute"):
        exec_module = module

    with tempfile.TemporaryDirectory() as tmp:
        checkout = Path(tmp) / "co"
        checkout.mkdir()
        interpreter = Path(tmp) / venv / "bin" / "python3"
        env = {"PATH": f"/usr/bin:/{path_head}"}
        seen: dict[str, Any] = {}

        def fake_execute(*_args: Any, **_kwargs: Any) -> Any:
            seen["env"] = dict(_args[2])
            return SimpleNamespace()

        passthrough = SimpleNamespace(wrap=lambda argv, _profile: argv)
        params = inspect.signature(exec_module._execute).parameters  # pyright: ignore
        kwargs: dict[str, Any] = {"backend": passthrough} if "backend" in params else {}
        patches = [mock.patch.object(exec_module.confined, "execute", fake_execute)]
        if hasattr(exec_module, "sandbox"):
            patches.append(mock.patch.object(exec_module.sandbox, "wrap", passthrough.wrap))
        with contextlib.ExitStack() as stack:
            for patch in patches:
                stack.enter_context(patch)
            exec_module._execute(  # pyright: ignore[reportPrivateUsage]
                [str(interpreter), "-m", "pytest"],
                Path(tmp) / "profile",
                checkout,
                env,
                5,
                Path(tmp) / "log",
                None,
                **kwargs,
            )
        got = seen["env"]
        assert got["PATH"].split(os.pathsep)[0] == str(interpreter.parent), got["PATH"]
        assert got.get("GIT_CONFIG_COUNT") == "1", got
        assert got.get("GIT_CONFIG_KEY_0") == "safe.directory", got
        assert got.get("GIT_CONFIG_VALUE_0") == os.path.realpath(checkout), got


@settings(max_examples=25, deadline=None)
@given(skipped=st.integers(min_value=1, max_value=5), passed=st.integers(min_value=1, max_value=5))
def test_a_skipped_test_among_collected_tests_is_explained_by_its_outcome(
    skipped: int, passed: int
) -> None:
    _need("cairnwork.reasons")
    from cairnwork.reasons import why_not_passed

    if "outcomes" not in inspect.signature(why_not_passed).parameters:
        extra: dict[str, Any] = {}
    else:
        outcomes = {f"tests/t.py::s{i}": "skipped" for i in range(skipped)}
        outcomes.update({f"tests/t.py::p{i}": "passed" for i in range(passed)})
        extra = {"outcomes": outcomes}
    reason = why_not_passed(
        ran_sandboxed=True,
        returncode=0,
        timed_out=False,
        mutated=(),
        survivors=0,
        log_too_big=False,
        tests_ran=False,
        all_skipped=False,
        **extra,
    )
    assert "skipped" in reason, reason
    assert f"{skipped} skipped" in reason, reason


@settings(max_examples=25, deadline=None)
@given(answers=st.lists(st.sampled_from([True, False, None]), min_size=1, max_size=6))
def test_strict_mode_refuses_a_guessable_blackbox_declaration_before_running(
    answers: list[bool | None],
) -> None:
    """ccad8172a1 (#1353): --require-protection refuses low entropy before any verification."""
    _need("cairnwork.verify_cli")
    from cairnwork import blackbox, verify_cli
    from cairnwork.intake import Intake
    from cairnwork.pipeline import TaskRejected

    cases = [
        {"id": f"case-{i}", "args": [], "kwargs": {}, "expected": answer}
        for i, answer in enumerate(answers)
    ]
    declared = blackbox.parse(
        json.dumps(
            {
                "salt": "ab" * 32,
                "checks": [{"id": "first-check", "module": "m", "function": "f", "cases": cases}],
            }
        ).encode()
    )
    called: list[bool] = []

    def candidate(*_args: Any, **_kwargs: Any) -> dict[str, Any]:
        called.append(True)
        return {"verified": True}

    args = SimpleNamespace(
        require_protection=True,
        blackbox="declaration.json",
        verifier=(),
        repo_path=".",
        base="0" * 40,
        candidate="1" * 40,
        allowed_file=["src/sample.py"],
        test_commit="deferred-commit",
        import_path=[],
    )
    with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
        if True:
            stack.enter_context(
                mock.patch.object(verify_cli, "_require_unmasked_state", lambda _intake: None)
            )
            stack.enter_context(mock.patch.object(blackbox, "load", lambda _path: declared))
            stack.enter_context(mock.patch.object(verify_cli, "verify_candidate", candidate))
            stack.enter_context(
                mock.patch.object(verify_cli, "account_can_read", lambda *_args: False)
            )
            refusal: BaseException | None = None
            try:
                verify_cli._run(Intake(Path(tmp) / "state"), args)  # pyright: ignore
            except Exception as exc:  # noqa: BLE001 - the refusal type and order are the property
                refusal = exc
    assert isinstance(refusal, TaskRejected), repr(refusal)
    assert refusal.code in {"BLACKBOX_LOW_ENTROPY", "BLACKBOX_TOO_FEW_CASES"}, refusal.code
    assert not called


def _stale_error(run_root: Path, candidate_tree: Path) -> str | None:
    """stale_run_error as the bug parents spell it: older ones take no candidate tree."""
    from cairnwork import run_scrub

    account = SimpleNamespace(run_root=run_root, user="acct", python="python3")
    if "candidate_tree" in inspect.signature(run_scrub.stale_run_error).parameters:
        return run_scrub.stale_run_error(account, candidate_tree)
    return run_scrub.stale_run_error(account)


@settings(max_examples=25, deadline=None)
@given(
    extra=st.sampled_from([0o020, 0o002, 0o022, 0o070, 0o007, 0o077]),
    base=st.sampled_from([0o700, 0o750, 0o755]),
)
def test_account_run_root_writable_by_group_or_others_is_never_accepted(
    extra: int, base: int
) -> None:
    """141bd1ad84 (#437 E): rmtree(root/private/run) follows a swapped private link."""
    _need("cairnwork.run_scrub")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "run-root"
        tree = Path(tmp) / "candidate"
        root.mkdir()
        tree.mkdir()
        try:
            os.chmod(root, base | extra)
            assert _stale_error(root, tree) is not None, oct(base | extra)
        finally:
            os.chmod(root, 0o700)
        os.chmod(root, base)
        try:
            assert _stale_error(root, tree) is None, oct(base)
        finally:
            os.chmod(root, 0o700)


@settings(max_examples=25, deadline=None)
@given(depth=st.lists(_NAME, min_size=0, max_size=3))
def test_account_run_root_inside_the_candidate_tree_is_never_accepted(depth: list[str]) -> None:
    """e9e47c642c (#437 R4): a run root under the candidate tree lets the candidate reach it."""
    _need("cairnwork.run_scrub")
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp) / "candidate"
        root = tree.joinpath(*depth, "run-root")
        root.mkdir(parents=True)
        os.chmod(root, 0o700)
        assert _stale_error(root, tree) is not None


@settings(max_examples=25, deadline=None)
@given(
    kind=st.sampled_from(["dangling_symlink", "file", "dir", "symlink_to_file"]),
    commit=st.text(alphabet="0123456789abcdef", min_size=40, max_size=40),
)
def test_a_used_test_commit_marker_of_any_kind_is_never_read_as_unused(
    kind: str, commit: str
) -> None:
    """148ab7fc2a (#234): the burn pre-check looks the marker up with lstat, not exists()."""
    _need("cairnwork.verify_candidate")
    from cairnwork import verify_candidate
    from cairnwork.deferred_tests import TestCommitRejected

    used_dir = getattr(verify_candidate, "USED_DIR", "verify-used-tests")
    with tempfile.TemporaryDirectory() as tmp:
        state = Path(tmp)
        (state / used_dir).mkdir(mode=0o700)
        marker = state / used_dir / commit
        intake = cast(Any, SimpleNamespace(state=state))
        verify_candidate._burn(intake, commit, record=False)  # pyright: ignore
        if kind == "dangling_symlink":
            os.symlink(state / "missing-target", marker)
        elif kind == "file":
            marker.write_text("")
        elif kind == "dir":
            marker.mkdir()
        else:
            (state / "target").write_text("")
            os.symlink(state / "target", marker)
        try:
            verify_candidate._burn(intake, commit, record=False)  # pyright: ignore
        except TestCommitRejected as exc:
            assert exc.code == "TEST_COMMIT_ALREADY_EXPOSED", exc.code
        else:
            raise AssertionError(f"a {kind} marker was read as an unused test commit")


@settings(max_examples=25, deadline=None)
@given(stem=st.text(alphabet=string.ascii_lowercase, min_size=6, max_size=10))
def test_tracked_root_module_is_allowed_only_when_it_shadows_nothing(stem: str) -> None:
    """49dfd6d236 (#115): a base-tracked root module with a fresh name is not protected input;
    one that shadows a standard-library module, or is untracked, stays protected."""
    _need("cairnwork.verifier_spec")
    import sys

    from cairnwork.verifier_spec import protected_verifier_inputs

    fresh = f"zq{stem}.py"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        (repo / fresh).write_text("x = 1\n")
        (repo / "json.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        extra: dict[str, Any] = {}
        accepted = inspect.signature(protected_verifier_inputs).parameters
        if {"repo", "base_commit", "python"} <= set(accepted):
            extra = {"repo": repo, "base_commit": base, "python": sys.executable}
        paths = (fresh, "json.py", "untracked_zq.py")
        protected = protected_verifier_inputs(paths, **extra)
        assert fresh not in protected, protected
        assert "json.py" in protected, protected
        assert "untracked_zq.py" in protected, protected


@settings(max_examples=25, deadline=None)
@given(stem=st.text(alphabet=string.ascii_lowercase, min_size=4, max_size=10))
def test_a_conftest_import_that_loads_a_file_the_test_commit_changes_is_refused(stem: str) -> None:
    """49079f2daa (#924): even an unchanged conftest may not import a changed file."""
    _need("cairnwork.conftest_check")
    from cairnwork.conftest_check import check_conftests
    from cairnwork.deferred_overlay import TestCommitRejected

    module = f"zq{stem}"
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        (repo / "conftest.py").write_text(f"import {module}\n")
        (repo / f"{module}.py").write_text("x = 1\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-q", "-m", "base")
        base = _git(repo, "rev-parse", "HEAD")
        (repo / f"{module}.py").write_text("x = 2\n")
        _git(repo, "commit", "-q", "-am", "tests")
        test_commit = _git(repo, "rev-parse", "HEAD")
        refusal: BaseException | None = None
        try:
            check_conftests(repo, base, test_commit, [f"{module}.py"])
        except Exception as exc:  # noqa: BLE001 - only the refusal type is the property
            refusal = exc
        assert isinstance(refusal, TestCommitRejected), repr(refusal)

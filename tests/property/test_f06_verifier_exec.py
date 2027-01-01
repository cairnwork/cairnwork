"""F06 (UNPORTABLE retry) verifier-run environment properties, reached through entries every
parent has, so the three early commits become expressible.

Each parent predates the modules the other F06 file imports, but the launcher itself exists
at every parent (``verifiers._execute``, later moved to ``verifier_exec._execute``) as does
``verifiers.run_verifiers``; both are located at run time, whichever module holds them.

- 08fb4fea64: test_launcher_puts_the_verifier_interpreter_first_on_path
- ff6dabfd64: test_launcher_trusts_exactly_the_checkout_for_git
- cdf91c1ca0: test_each_checkout_sits_alone_in_its_own_work_directory

No process is started: ``confined.execute`` is replaced by a recorder and ``_run_one`` by a stub.
"""

from __future__ import annotations

import importlib
import inspect
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

from cairnwork import confined, verifiers

_PROPERTY_SETTINGS = settings(
    max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")), deadline=None
)
_NAME = st.text(alphabet="abcdefghijklmnopqrstuvwxyz0123456789_", min_size=1, max_size=12)


def _launcher() -> Any:
    for name in ("cairnwork.verifier_exec", "cairnwork.verifiers"):
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name != name:
                raise
            continue
        if hasattr(module, "_execute"):
            return module
    raise AssertionError("no module holds the verifier launcher _execute")


def _launch(argv: list[str], checkout: Path, env: dict[str, str]) -> dict[str, str]:
    """Run the launcher with ``confined.execute`` recorded; return the env it hands over."""
    module: Any = _launcher()
    seen: list[dict[str, str]] = []

    def record(_argv: Any, _cwd: Any, child_env: Any, *_rest: Any, **_kw: Any) -> Any:
        seen.append(dict(child_env))
        return 0, False, ()

    wanted: dict[str, Any] = {
        "argv": argv,
        "profile_path": Path("/nonexistent/profile.sb"),
        "checkout": checkout,
        "env": env,
        "timeout": 5,
        "log_path": Path("/nonexistent/log"),
        "account": None,
        "backend": SimpleNamespace(wrap=lambda a, _p: list(a)),
    }
    params = inspect.signature(module._execute).parameters
    with mock.patch.object(confined, "execute", record):
        module._execute(**{key: value for key, value in wanted.items() if key in params})
    assert seen, "the launcher never reached confined.execute"
    return seen[0]


@_PROPERTY_SETTINGS
@given(
    dirs=st.lists(_NAME, min_size=1, max_size=3),
    inherited=st.one_of(st.none(), st.just("/usr/bin:/bin"), st.just("")),
)
def test_launcher_puts_the_verifier_interpreter_first_on_path(
    dirs: list[str], inherited: str | None
) -> None:
    """Plain ``python`` in a verified test is the verifier's own interpreter: its bin directory
    leads PATH whatever PATH the run started with (08fb4fea64)."""
    bin_dir = "/venv/" + "/".join(dirs) + "/bin"
    env = {} if inherited is None else {"PATH": inherited}
    child = _launch([f"{bin_dir}/python", "-m", "pytest"], Path("/work/checkout"), env)
    assert child.get("PATH", "").split(os.pathsep)[0] == bin_dir


@_PROPERTY_SETTINGS
@given(parts=st.lists(_NAME, min_size=1, max_size=4))
def test_launcher_trusts_exactly_the_checkout_for_git(parts: list[str]) -> None:
    """The run account does not own the checkout, so git needs ``safe.directory`` for exactly
    that checkout and nothing wider (ff6dabfd64)."""
    with tempfile.TemporaryDirectory() as tmp:
        checkout = Path(tmp).joinpath(*parts)
        checkout.mkdir(parents=True)
        child = _launch(["/venv/bin/python"], checkout, {"PATH": "/usr/bin"})
    assert child.get("GIT_CONFIG_COUNT") == "1"
    assert child.get("GIT_CONFIG_KEY_0") == "safe.directory"
    assert child.get("GIT_CONFIG_VALUE_0") == os.path.realpath(checkout)
    assert child["GIT_CONFIG_VALUE_0"] not in ("*", "/")


def _repo(root: Path) -> str:
    repo = root / "repo"
    repo.mkdir()
    run = ["git", "-C", str(repo)]
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    subprocess.run([*run, "init", "-q", "-b", "main", "--template="], check=True, env=env)
    (repo / "t.py").write_text("def test_x():\n    pass\n")
    subprocess.run([*run, "add", "-A"], check=True, env=env)
    commit = [*run, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-qm", "c"]
    subprocess.run(commit, check=True, env=env)
    out = subprocess.run([*run, "rev-parse", "HEAD"], check=True, env=env, capture_output=True)
    return out.stdout.decode().strip()


def _run_with_stub(root: Path, count: int) -> list[Path]:
    """Call the public ``run_verifiers`` (either signature) with ``_run_one`` stubbed; return the
    checkout paths the runs were given."""
    commit = _repo(root)
    repo, run_root = root / "repo", root / "runs"
    specs: Any = tuple(
        verifiers.parse_verifier(f"v{i}", ["python3", "-m", "pytest", "tests/t.py"])
        if hasattr(verifiers, "parse_verifier")
        else importlib.import_module("cairnwork.verifier_spec").parse_verifier(
            f"v{i}", ["python3", "-m", "pytest", "tests/t.py"]
        )
        for i in range(count)
    )
    checkouts: list[Path] = []

    def stub(*args: Any, **_kw: Any) -> object:
        checkouts.append(next(a for a in args if isinstance(a, Path) and run_root in a.parents))
        return object()

    params = inspect.signature(verifiers.run_verifiers).parameters
    with mock.patch.object(verifiers, "_run_one", stub):
        if "ctx" in params:
            ctx_module = importlib.import_module("cairnwork.verify_context")
            ctx = ctx_module.VerifyContext(repo, run_root, python=sys.executable, hash_seed="1")
            run_verifiers: Any = verifiers.run_verifiers
            run_verifiers(ctx, commit, specs, "r1")
        else:
            run_verifiers_old: Any = verifiers.run_verifiers
            run_verifiers_old(repo, commit, specs, run_root, "r1", python=sys.executable)
    return checkouts


@settings(max_examples=int(os.environ.get("PROP_MAX_EXAMPLES", "25")) // 5 or 1, deadline=None)
@given(count=st.integers(min_value=1, max_value=3))
def test_each_checkout_sits_alone_in_its_own_work_directory(count: int) -> None:
    """Tests may write next to their repository; that must stay inside their own run, so every
    checkout has a private directory under the run root and shares it with nobody (cdf91c1ca0)."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        checkouts = _run_with_stub(root, count)
        assert len(checkouts) == count
        parents = {path.parent for path in checkouts}
        assert len(parents) == count, "two checkouts share one work directory"
        for path in checkouts:
            assert path.parent != root / "runs", "the checkout sits directly in the run root"
            assert path.parent.parent == root / "runs"

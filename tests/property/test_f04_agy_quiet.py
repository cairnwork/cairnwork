"""F04 (42d71ae99b, ddc359a0ba): the agy wait bound and error order, and the quiet-file rule.

Agy: the wall-clock wait of a dispatched run includes the pool wait, and a cleanup failure never
replaces the error already in flight.  Quiet: a dropped base file with no sys.path / plugin word
is still not quiet when its top level (or the base file it imports) runs code.
"""

import importlib
import os
import subprocess
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

PROP = settings(max_examples=25, deadline=None)
_STREAM = SimpleNamespace(close=lambda: None)


def _need(module: str, attr: str) -> Any:
    """Return ``module.attr``; only PROP_PARENT_MODE=1 turns an absent target into a skip."""
    try:
        loaded = importlib.import_module(module)
    except ModuleNotFoundError as exc:
        if not exc.name or not (module == exc.name or module.startswith(exc.name + ".")):
            raise
    else:
        if hasattr(loaded, attr):
            return getattr(loaded, attr)
    if os.environ.get("PROP_PARENT_MODE") == "1":
        pytest.skip(f"{module}.{attr} not present in this revision")
    pytest.fail(f"{module}.{attr} not present in this revision")


def _worker(timeout: int, pool_wait: int) -> Any:
    worker = _need("cairnwork.workers.agy", "AgyWorker")
    dispatch = _need("cairnwork.workers.agy_dispatch", "Dispatch")
    return worker(timeout_seconds=timeout, dispatch=dispatch(path="d", pool_wait_seconds=pool_wait))


@PROP
@given(st.integers(1, 500), st.integers(-100, 400))
def test_the_wait_for_a_dispatched_run_includes_the_pool_wait(timeout, pool):
    """process.wait(timeout=...) is the run limit plus a minute plus any pool wait."""
    agy = importlib.import_module("cairnwork.workers.agy")
    seen: dict[str, Any] = {}
    process = SimpleNamespace(
        returncode=0,
        stdin=_STREAM,
        stdout=_STREAM,
        stderr=_STREAM,
        wait=lambda **kwargs: seen.update(kwargs),
    )
    worker = _worker(timeout, pool)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(agy, "_stop", lambda *_a: (False, SimpleNamespace(gone=True), 0))
        monkeypatch.setattr(type(worker), "_fence", lambda *_a: None)
        worker._await(process, None, None, ("attempt", "mark", ()), None, "log")
    assert seen == {"timeout": timeout + 60 + max(0, pool)}, (seen, timeout, pool)


@PROP
@given(st.text(alphabet="abcdef", min_size=1, max_size=6), st.text(alphabet="ghijkl", min_size=1))
def test_a_cleanup_failure_never_replaces_the_error_already_in_flight(first, second):
    """ask_to_stop fails, then _stop fails: the first error leaves, the second is its cause."""
    agy = importlib.import_module("cairnwork.workers.agy")
    process = SimpleNamespace(
        returncode=0,
        stdin=_STREAM,
        stdout=_STREAM,
        stderr=_STREAM,
        poll=lambda: 0,
        wait=lambda **_k: (_ for _ in ()).throw(subprocess.TimeoutExpired("agy", 1)),
    )

    def ask_fail(_process: Any) -> None:
        raise ValueError(first)

    def stop_fail(*_args: Any) -> None:
        raise RuntimeError(second)

    worker = _worker(100, 0)
    with pytest.MonkeyPatch.context() as monkeypatch:
        monkeypatch.setattr(agy.agy_dispatch, "ask_to_stop", ask_fail)
        monkeypatch.setattr(agy, "_stop", stop_fail)
        with pytest.raises(BaseException) as caught:  # noqa: PT011
            worker._await(process, None, None, ("attempt", "mark", ()), None, "log")
    assert isinstance(caught.value, ValueError) and str(caught.value) == first, repr(caught.value)
    assert isinstance(caught.value.__cause__, RuntimeError), repr(caught.value.__cause__)


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=x", "-c", "user.email=x@x", *args],
        check=True,
        capture_output=True,
        text=True,
    ).stdout.strip()


def _quiet(files: dict[str, str], dropped: str) -> bool:
    quiet = _need("cairnwork.base_fixture_names", "_quiet")
    with tempfile.TemporaryDirectory(prefix="f04-quiet-") as temp:
        return _quiet_in(Path(temp), quiet, files, dropped)


def _quiet_in(tmp: Path, quiet: Any, files: dict[str, str], dropped: str) -> bool:
    _git(tmp, "init", "-q")
    for name, text in files.items():
        (tmp / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp / name).write_text(text, encoding="utf-8")
    _git(tmp, "add", "-A")
    _git(tmp, "commit", "-qm", "base")
    task = SimpleNamespace(repo=tmp, base_commit=_git(tmp, "rev-parse", "HEAD"))
    return quiet(task, (dropped,))


_NUM = st.integers(0, 999)
_DYNAMIC = st.sampled_from(["helper_{n}()\n", "X = helper_{n}()\n", "if True:\n    helper_{n}\n"])
_STATIC = st.sampled_from(
    ["X = {n}\n", "def f_{n}():\n    return {n}\n", "class C{n}:\n    pass\n"]
)


@PROP
@given(_NUM, _DYNAMIC, _STATIC)
def test_a_dropped_file_that_runs_code_at_import_is_not_quiet(n, dyn, stat):
    """No signal word does not make a file quiet: code run at import time decides it."""
    assert _quiet({"tests/test_x.py": dyn.format(n=n)}, "tests/test_x.py") is False
    assert _quiet({"tests/test_x.py": stat.format(n=n)}, "tests/test_x.py") is True


@PROP
@given(_NUM, _DYNAMIC)
def test_a_dropped_file_importing_a_dynamic_base_helper_is_not_quiet(n, dyn):
    """The base file a dropped file imports is read too: a dynamic helper makes it not quiet."""
    files = {"tests/test_x.py": "import helper\n", "tests/helper.py": dyn.format(n=n)}
    assert _quiet(files, "tests/test_x.py") is False

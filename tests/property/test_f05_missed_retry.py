"""F05 retry of the five MISSED commits (their parent stayed green on the family tests).

Commit -> property (the parent of that commit is red, main is green):
  9e84b3fe1f  test_receipt_observing_a_required_id_twice_is_inconsistent
  47c092760c  test_process_group_is_signalled_while_the_leader_is_unreaped
  aa18d880e1  test_ambiguous_base_binding_stays_dropped
  92b1f75402  test_shared_clone_notes_ref_never_decides_publish
  fb53dcf005  test_retries_exhausted_survives_a_failed_cleanup

Every entry used exists at the parent (publish_bundle, confined.execute, p2p_collect.classify,
verify_response._parts_problem); nothing from the fix is imported.
"""

from __future__ import annotations

import importlib
import inspect
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import example, given, settings
from hypothesis import strategies as st

_PROP = int(os.environ.get("PROP_MAX_EXAMPLES", "25"))
_FAST = settings(max_examples=_PROP, deadline=None)
_GIT = settings(max_examples=min(_PROP, 6), deadline=None)  # each example builds git repos
_IDS = st.lists(st.text("abcdefghij-_0123456789", min_size=1, max_size=8), min_size=1, max_size=4)


@given(
    ids=_IDS.map(lambda x: list(dict.fromkeys(x))), extra=st.integers(1, 3), pick=st.integers(0, 3)
)
@example(ids=["pytest"], extra=1, pick=0)
@_FAST
def test_receipt_observing_a_required_id_twice_is_inconsistent(
    ids: list[str], extra: int, pick: int
) -> None:
    """A Core-required verifier id is observed at most once (9e84b3fe1f, #449)."""
    from cairnwork_attest.verify_response import _parts_problem

    names = ("acceptance_contract_hash", "change_set_hash", "verification_plan_hash")
    hashes = {name: f"h-{name}" for name in names}
    once = [{"verifier_id": item, "status": "PASS"} for item in ids]
    victim = ids[pick % len(ids)]
    request: dict[str, Any] = {
        "acceptance_contract": {"required_verifier_ids": list(ids)},
        "verification_plan": {"required_verifier_ids": list(ids), **hashes},
        "evidence_bundle": {**hashes, "observations": once},
    }
    del request["verification_plan"]["verification_plan_hash"]

    def check(observations: list[dict[str, Any]]) -> Any:
        request["evidence_bundle"]["observations"] = observations
        return _parts_problem({"verifier_observations": observations}, request, hashes)

    assert check(once) is None  # a receipt observing each id once stays valid
    twice = once + [{"verifier_id": victim, "status": "PASS"}] * extra
    result = check(twice)
    assert result is not None and result.code == "RECEIPT_INCONSISTENT", result


@given(code=st.integers(0, 7))
@settings(max_examples=min(_PROP, 8), deadline=None)
def test_process_group_is_signalled_while_the_leader_is_unreaped(code: int) -> None:
    """The group is signalled before the exited leader is reaped, so its pgid cannot already have
    been handed to an unrelated process (47c092760c, #1163); the exit status survives."""
    from cairnwork import confined

    states: list[Any] = []
    real = confined._kill_group

    def spy(pgid: int) -> None:
        try:
            os.kill(pgid, 0)  # an unreaped (zombie) leader still exists; a reaped one is gone
            seen: Any = "unreaped"
        except ProcessLookupError:
            seen = "reaped"
        states.append(seen)
        real(pgid)

    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp) / "work"
        work.mkdir()
        extra: dict[str, Any] = {}
        if "scope_roots" in inspect.signature(confined.execute).parameters:
            extra["scope_roots"] = (Path(tmp),)
        env = {**os.environ, confined.RUN_TOKEN_VAR: "t-1163"}
        with (
            mock.patch.object(confined, "_kill_group", spy),
            mock.patch.object(confined, "_sweep_survivors", lambda *_a, **_k: 0),
        ):
            got = confined.execute(
                [sys.executable, "-c", f"raise SystemExit({code})"],
                work,
                env,
                10,
                Path(tmp) / "out.log",
                **extra,
            )
    assert (got[0], got[1]) == (code, False)
    assert len(states) == 1
    assert states[0] == "unreaped", "the leader was reaped before its group was signalled"


def _close_pipes(call: Callable[[], Any]) -> Any:
    """Run ``call`` and close the pipes of every child it started. The classifier child's pipes
    stay open after it exits, so hundreds of examples reach the default 256-descriptor limit and
    every later child fails to start ("child process failed"), which is not what is asserted."""
    started: list[Any] = []

    class _Tracked(subprocess.Popen):  # type: ignore[type-arg]
        def __init__(self, *a: Any, **k: Any) -> None:
            super().__init__(*a, **k)
            started.append(self)

    try:
        with mock.patch.object(subprocess, "Popen", _Tracked):
            return call()
    finally:
        for proc in started:
            for pipe in (proc.stdin, proc.stdout):
                if pipe is not None:
                    pipe.close()


_CLASS = st.text("ABCDEFGH", min_size=1, max_size=3).map(lambda s: "K" + s)
_AMBIGUOUS = (
    "from unittest import TestCase\n{b} = Other\nclass A({b}): pass\n",
    "from unittest import TestCase\nfrom other import TestCase\nclass A(TestCase): pass\n",
    "class {b}: pass\n{b} = Other\nclass A({b}): pass\n",
    "class {b}: pass\n{b} = inject({b})\nclass A({b}): pass\n",
    "class {b}: pass\n{b}.__init_subclass__ = classmethod(f)\nclass A({b}): pass\n",
    "class {b}:\n    __init_subclass__ = classmethod(f)\nclass A({b}): pass\n",
    "class {b}:\n    if True:\n        def __init_subclass__(cls): pass\nclass A({b}): pass\n",
)


@given(index=st.integers(0, len(_AMBIGUOUS) - 1), base=_CLASS)
@_FAST
def test_ambiguous_base_binding_stays_dropped(index: int, base: str) -> None:
    """A base whose binding is rebound, decorated or hooked may add the test: the node id is
    dropped from the comparison, never reported as removed (aa18d880e1, #1077)."""
    from cairnwork.p2p_collect import classify as _classify

    def classify(*args: Any) -> Any:  # main wants an explicit (empty) exposure fact to decide
        kwargs = {"exposed": ()} if "exposed" in inspect.signature(_classify).parameters else {}
        return _close_pipes(lambda: _classify(*args, **kwargs))

    test_id = "t.py::A::test_x"
    head = _AMBIGUOUS[index].format(b=base)
    base_file = "class A:\n    def test_x(self): pass\n"
    side = classify({test_id}, set(), {"t.py"}, lambda _p: head, lambda _p: base_file)
    assert side.removed == set()
    assert side.dropped == {test_id}


def test_unambiguous_base_proves_the_test_is_gone() -> None:
    """Control for the property above: a plain base proves the test is gone. Kept out of the
    property so each example makes one classifier child, not two (hundreds of children in one
    process make the host child die with no verdict, which is not what the property asserts)."""
    from cairnwork.p2p_collect import classify as _classify

    test_id, base = "t.py::A::test_x", "KA"
    kwargs = {"exposed": ()} if "exposed" in inspect.signature(_classify).parameters else {}
    base_file = "class A:\n    def test_x(self): pass\n"
    plain = _classify(
        {test_id},
        set(),
        {"t.py"},
        lambda _p: f"class {base}: pass\nclass A({base}): pass\n",
        lambda _p: base_file,
        **kwargs,
    )
    assert plain.removed == {test_id}


def _attest_helpers() -> Any:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "attest"))
    return importlib.import_module("publish_helpers")


@contextmanager
def _env(tmp: Path) -> Iterator[Any]:
    """Publish helpers under the production git environment (the production_git_env fixture)."""
    from conftest import injected_test_git_env

    with mock.patch.dict(os.environ):
        for key in injected_test_git_env(os.environ):
            os.environ.pop(key, None)
        yield _attest_helpers()


def _key(seed: bytes) -> Any:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    return Ed25519PrivateKey.from_private_bytes(seed)


def _second(src: Path) -> str:
    from conftest import git

    (src / "second.txt").write_text("second\n")
    git(src, "add", "second.txt")
    git(src, "commit", "-m", "second")
    return git(src, "rev-parse", "HEAD")


@given(seed=st.binary(min_size=32, max_size=32), mode=st.sampled_from(["local-note", "moved"]))
@_GIT
def test_shared_clone_notes_ref_never_decides_publish(seed: bytes, mode: str) -> None:
    """A note sitting only in the shared clone's notes ref is never taken for a published one,
    and the push sends the captured note commit, not whatever the shared ref moved to
    (92b1f75402, #510)."""
    from cairnwork_attest.publish import _git, publish_bundle

    with tempfile.TemporaryDirectory() as raw, _env(Path(raw)) as helpers:
        tmp, key = Path(raw), _key(seed)
        src, bare, first = helpers.make_publish_env(tmp)
        first_bundle = helpers._write_bundle(tmp, helpers._make_bundle_bytes(first, key), "a.json")
        assert publish_bundle(first_bundle, src, first).code == "PUBLISHED"
        remote_tip = helpers._remote_tip(bare)
        candidate = _second(src)
        bundle = helpers._write_bundle(tmp, helpers._make_bundle_bytes(candidate, key), "b.json")
        blob = _git(src, "hash-object", "-w", "--no-filters", "--stdin", input=bundle.read_bytes())
        fired: list[bool] = []
        ref = helpers._NOTES_REF

        def run(repo: Path, *args: str, input: bytes | None = None) -> Any:
            if mode == "moved" and args[:1] == ("push",) and not fired:
                fired.append(True)
                _git(repo, "update-ref", ref, remote_tip)
            done = _git(repo, *args, input=input)
            if mode == "local-note" and args[:1] == ("fetch",) and not fired:
                fired.append(True)
                note = ("notes", f"--ref={ref}", "add", "-C", blob.stdout.strip(), candidate)
                _git(repo, *note)
            return done

        result = publish_bundle(bundle, src, candidate, run=run)
        assert result.code == "PUBLISHED", result
        assert helpers._remote_tip(bare) == result.notes_tip != remote_tip
        assert helpers._read_note_from_bare(bare, candidate).encode() == bundle.read_bytes()


@given(seed=st.binary(min_size=32, max_size=32), attempts=st.integers(1, 3))
@_GIT
def test_retries_exhausted_survives_a_failed_cleanup(seed: bytes, attempts: int) -> None:
    """When every push is rejected and removing the private ref also fails, the result still says
    the retries were exhausted next to the cleanup error (fb53dcf005, #1141)."""
    from cairnwork_attest import publish
    from cairnwork_attest.publish import _git, publish_bundle

    with tempfile.TemporaryDirectory() as raw, _env(Path(raw)) as helpers:
        tmp, key = Path(raw), _key(seed)
        src, _bare, first = helpers.make_publish_env(tmp)
        first_bundle = helpers._write_bundle(tmp, helpers._make_bundle_bytes(first, key), "a.json")
        assert publish_bundle(first_bundle, src, first).code == "PUBLISHED"
        candidate = _second(src)
        bundle = helpers._write_bundle(tmp, helpers._make_bundle_bytes(candidate, key), "b.json")
        pushes = [0]

        def run(repo: Path, *args: str, input: bytes | None = None) -> Any:
            if args[:1] == ("push",):
                pushes[0] += 1
                err = "error: failed to push some refs\n ! [rejected] non-fast-forward\n"
                return subprocess.CompletedProcess(args, 1, "", err)
            if args[:2] == ("update-ref", "-d") and pushes[0] >= attempts:
                return subprocess.CompletedProcess(args, 1, "", "cannot delete ref: locked\n")
            return _git(repo, *args, input=input)

        with mock.patch.object(publish, "_backoff", lambda _attempt: None):
            result = publish_bundle(bundle, src, candidate, max_attempts=attempts, run=run)
        assert not result.ok
        assert result.code == "LOCAL_REF_RESET_FAILED", result
        assert result.detail is not None and "locked" in result.detail
        assert "retries exhausted" in result.detail.lower(), result.detail

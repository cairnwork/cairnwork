"""#1880 (Fixes #1878): a node target does not cover a changed test file that may hold a changed
test the static reader cannot see; only a target naming the whole file does. Both halves of the fix
are asserted. The producer (``tests_with_teeth``) asks what pytest collects: an id the reader does
not list, or a file whose ids are unknown (collector error, skip, no id, no record at all), refuses
node targets before the base run. A class shape the reader cannot read does so in the producer and
in the full receiver (``coverage_problem``), for a changed file and for a new one. The controls: a
whole-file target is accepted, so are node targets for a readable file whose collected ids are all
listed (parametrized cases included), and a change of comments only is not a changed shape.

The test commits are real git commits; pytest's collect-only run and the base run are faked."""

from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
import pytest
from hypothesis import example, given
from hypothesis import strategies as st

from cairnwork import deferred_collected, pipeline_judge
from cairnwork import deferred_tests as dt
from cairnwork.collect_reader import Collected
from cairnwork_attest.verify_coverage import coverage_problem

_PATH = "tests/test_gen.py"
_NAME = st.from_regex(r"[a-z]{1,6}", fullmatch=True)
_VALUE = st.integers(0, 99)
_HEAD = "import typing\nimport unittest\n\nimport helpers\n\n\n"
_VISIBLE = "def test_{name}():\n    assert {value}\n\n\n"
_METHOD = "    def test_h(self):\n        assert {value}\n"
_OPAQUE = (
    "class Hid(helpers.Base):\n" + _METHOD,
    "class Hid(helpers.base()):\n" + _METHOD,
    "class Hid(typing.Generic[helpers.T]):\n" + _METHOD,
    "class Hid(*helpers.BASES):\n" + _METHOD,
    "class Hid(unittest.TestCase, metaclass=type):\n" + _METHOD,
    "def make():\n    class Hid(unittest.TestCase):\n        def test_h(self):\n"
    "            assert {value}\n\n    return Hid\n\n\nHid = make()\n",
)
# the changed code is a value a helper builds a test from, under a name only pytest learns
_HELPED = "built = helpers.build({value})\n"
_UNKNOWN = ("unlisted id", "collector error", "skipped", "no id", "no record")


class _ReachedBaseRun(Exception):
    pass


@dataclass(frozen=True)
class _Spec:
    targets: tuple[str, ...]
    collect_only: bool = True


def _git(repo: Path, *args: str) -> str:
    config = ("user.name=t", "user.email=t@t", "commit.gpgsign=false", "core.autocrlf=false")
    argv = ["git", "-C", str(repo), *(part for item in config for part in ("-c", item)), *args]
    return subprocess.run(argv, check=True, capture_output=True, text=True).stdout.strip()


def _commit(repo: Path, text: str | None) -> str:
    path = repo / (_PATH if text is not None else "README")
    path.parent.mkdir(exist_ok=True)
    path.write_text(text if text is not None else "base\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "c")
    return _git(repo, "rev-parse", "HEAD")


@contextmanager
def _commits(old: str | None, new: str) -> Iterator[tuple[Path, str, str]]:
    """A repo, its base commit (with the test file ``old``, or without it) and a test commit."""
    with tempfile.TemporaryDirectory() as tmp:
        repo = Path(tmp)
        _git(repo, "init", "-q")
        base = _commit(repo, old)
        yield repo, base, _commit(repo, new)


def _text(name: str, value: int, rest: str) -> str:
    return _HEAD + _VISIBLE.format(name=name, value=value) + rest.format(value=value)


def _produce(repo, base, head, targets: tuple[str, ...], record: Collected | None) -> str:
    """What the producer does with a verifier's ``targets`` when pytest collects ``record``."""

    def base_run(*_args, **_kwargs):
        raise _ReachedBaseRun

    task = SimpleNamespace(
        repo=repo,
        base_commit=base,
        test_commit=head,
        test_roots=("tests",),
        test_store=None,
        origin_url=None,
    )
    result = SimpleNamespace(attempt_id="a", logs=[])
    ctx: Any = None  # only the faked runs would read it
    with pytest.MonkeyPatch.context() as patch:
        fixtures = deferred_collected.base_fixture_names
        patch.setattr(fixtures, "check_with_base", lambda *_a, **_k: None)
        patch.setattr(deferred_collected, "_collect_all", lambda *_a, **_k: record)
        patch.setattr(pipeline_judge, "run_verifiers", base_run)
        try:
            pipeline_judge.tests_with_teeth(task, (_Spec(targets),), result, ctx)
        except _ReachedBaseRun:
            return "base run"
        except dt.TestCommitRejected as exc:
            return exc.code
    raise AssertionError("neither refused nor run")


def _record(kind: str, name: str, extra: str) -> Collected | None:
    listed = (f"{_PATH}::test_{name}[0]", f"{_PATH}::test_{name}[1]")
    return {
        "all listed": Collected(ids=listed),
        "unlisted id": Collected(ids=(*listed, f"{_PATH}::test_{extra}_built")),
        "collector error": Collected(ids=listed, error_files=(_PATH,)),
        "skipped": Collected(ids=listed, skipped_files=(_PATH,)),
        "no id": Collected(),
        "no record": None,
    }[kind]


@given(kind=st.sampled_from(_UNKNOWN), name=_NAME, extra=_NAME, value=_VALUE)
@example(kind="unlisted id", name="a", extra="b", value=1)
@example(kind="no record", name="a", extra="b", value=1)
@example(kind="collector error", name="a", extra="b", value=1)
@example(kind="skipped", name="a", extra="b", value=1)
@example(kind="no id", name="a", extra="b", value=1)
def test_what_pytest_collects_or_cannot_tell_needs_the_whole_file(kind, name, extra, value):
    old, new = _text(name, value, _HELPED), _text(name, value + 1, _HELPED)
    node = f"{_PATH}::test_{name}"
    with _commits(old, new) as (repo, base, head):
        record = _record(kind, name, extra)
        assert _produce(repo, base, head, (node,), record) == "DEFERRED_TESTS_NOT_TARGETED"
        assert _produce(repo, base, head, (_PATH,), record) == "base run"
        assert _produce(repo, base, head, (node,), _record("all listed", name, extra)) == "base run"


def _receive(repo, base, head, targets: tuple[str, ...]):
    argv = ["python3", "-m", "pytest", "-q", *targets]
    binding = {"base": base, "test_commit": head, "test_paths": [_PATH], "verifiers": [["v", argv]]}
    request = {"acceptance_contract": {"required_verifier_ids": ["v"]}}
    ctx = SimpleNamespace(full=True, repo=repo, policy={}, binding=binding, request=request)
    return coverage_problem(ctx)


@given(shape=st.sampled_from(_OPAQUE), name=_NAME, value=_VALUE, new_file=st.booleans())
@example(shape=_OPAQUE[0], name="a", value=1, new_file=False)
@example(shape=_OPAQUE[5], name="a", value=1, new_file=True)
def test_an_unreadable_class_shape_needs_the_whole_file(shape, name, value, new_file):
    old = None if new_file else _text(name, value, shape)
    node = f"{_PATH}::test_{name}"
    # every test the reader could list is named, so only the shape is left to refuse
    nodes = (node, f"{_PATH}::Hid::test_h")
    with _commits(old, _text(name, value + 1, shape)) as (repo, base, head):
        record = Collected(ids=(node,))
        assert _produce(repo, base, head, nodes, record) == "DEFERRED_TESTS_NOT_TARGETED"
        assert _produce(repo, base, head, (_PATH,), record) == "base run"
        refused = _receive(repo, base, head, nodes)
        assert refused is not None and refused.code == "TEST_PATH_NOT_TARGETED", refused
        assert _receive(repo, base, head, (_PATH,)) is None


@given(shape=st.sampled_from(_OPAQUE), name=_NAME, value=_VALUE)
@example(shape=_OPAQUE[0], name="a", value=1)
def test_a_readable_file_or_a_comment_only_change_needs_no_whole_file(shape, name, value):
    from cairnwork.deferred_opaque import whole_file_required

    node = f"{_PATH}::test_{name}"
    with _commits(_text(name, value, ""), _text(name, value + 1, "")) as (repo, base, head):
        assert _receive(repo, base, head, (node,)) is None
    old = _text(name, value, shape)
    with _commits(old, old + "# note\n") as (repo, base, head):
        assert whole_file_required(repo, base, head, (_PATH,)) == frozenset()
    with _commits(old, _text(name, value + 1, shape)) as (repo, base, head):
        assert whole_file_required(repo, base, head, (_PATH,)) == {_PATH}

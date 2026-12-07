# ruff: noqa: E501, BLE001
# pyright: reportArgumentType=false, reportCallIssue=false, reportOptionalMemberAccess=false, reportOptionalSubscript=false, reportIndexIssue=false, reportRedeclaration=false
"""Shared harness for the state-machine (SM) invariants: no tests live here.

Each state machine is a ``Spec``: a small model written in the test files (Python, independent of
src/) plus adapters to the real program. Two drivers use it:

- ``explore``: breadth-first search over the MODEL's reachable states. Every reachable state is
  snapshotted on disk (the real stores are plain files); every enabled action is replayed on a
  copy of that snapshot, and the real outcome and the real state must equal the model's. It
  returns the state count and every edge, so the SM tests can assert their property on the
  program's own answers, not only on model equality.
- ``make_machine``: a Hypothesis RuleBasedStateMachine that drives the real program step by step
  with random enabled actions and compares to the model after every step.
"""

from __future__ import annotations

import copy
import shutil
import tempfile
from collections.abc import Callable
from contextlib import ExitStack
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import inv_profiles  # noqa: F401  (Hypothesis default/deep profiles)
from hypothesis import settings
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, invariant, rule


@dataclass
class Spec:
    name: str
    init: Callable[[], Any]  # fresh model state (plain, deep-copyable data)
    open: Callable[[Path], Any]  # open the real stores living in a directory
    actions: list
    enabled: Callable[[Any, Any], bool]
    step_model: Callable[[Any, Any], Any]  # mutates the model, returns the outcome
    step_real: Callable[[Any, Any], Any]  # acts on the real stores, returns the same outcome form
    obs_model: Callable[[Any], Any]
    obs_real: Callable[[Any], Any]
    key: Callable[[Any], Any]  # model state -> hashable BFS identity
    seed: Callable[[Any], None] = lambda real: None  # the real stores' initial content
    patch: Callable[[], ExitStack] = (
        ExitStack  # environment doubles (sweeps, hooks), entered per run
    )


@dataclass
class Edge:
    before: Any  # model state before the action
    action: Any
    outcome: Any  # the REAL program's outcome
    obs_before: Any
    obs_after: Any  # the REAL program's state after


@dataclass
class Explored:
    states: int
    edges: list[Edge] = field(default_factory=list)
    observations: list[Any] = field(default_factory=list)  # real state of every reachable state


def explore(spec: Spec, workdir: Path, max_states: int = 600) -> Explored:
    with spec.patch():
        root = workdir / "s0"
        root.mkdir(parents=True)
        real = spec.open(root)
        spec.seed(real)
        model = spec.init()
        assert spec.obs_model(model) == spec.obs_real(real), f"{spec.name}: initial state differs"
        out_obs0 = spec.obs_real(real)
        seen = {spec.key(model): None}
        queue = [(model, root, (), out_obs0)]
        out = Explored(states=1, observations=[out_obs0])
        counter = 0
        while queue:
            state, snap, path, obs0 = queue.pop(0)
            for action in spec.actions:
                if not spec.enabled(state, action):
                    continue
                counter += 1
                work = workdir / f"w{counter}"
                shutil.copytree(snap, work, symlinks=True)
                real = spec.open(work)
                m2 = copy.deepcopy(state)
                before = obs0
                want = spec.step_model(m2, action)
                got = spec.step_real(real, action)
                trail = [*path, action]
                assert got == want, (
                    f"{spec.name}: outcome after {trail}: program {got!r} model {want!r}"
                )
                after = spec.obs_real(real)
                assert after == spec.obs_model(m2), (
                    f"{spec.name}: state after {trail}: program {after!r} model {spec.obs_model(m2)!r}"
                )
                out.edges.append(Edge(state, action, got, before, after))
                k2 = spec.key(m2)
                if k2 in seen:
                    shutil.rmtree(work)
                    continue
                seen[k2] = work
                out.states += 1
                out.observations.append(after)
                assert out.states <= max_states, f"{spec.name}: more than {max_states} states"
                queue.append((m2, work, tuple(trail), after))
    return out


def make_machine(spec: Spec, steps: int = 20, examples: int = 25):
    """A Hypothesis machine comparing the real program with the model after every step."""

    class Machine(RuleBasedStateMachine):
        def __init__(self):
            super().__init__()
            self._stack = ExitStack()
            self._tmp = tempfile.TemporaryDirectory(prefix=f"inv-{spec.name}-")
            self._stack.enter_context(spec.patch())
            self.real = spec.open(Path(self._tmp.name))
            spec.seed(self.real)
            self.model = spec.init()

        @rule(data=st.data())
        def act(self, data):
            options = [a for a in spec.actions if spec.enabled(self.model, a)]
            if not options:
                return  # bounded model: nothing enabled at its cap
            action = data.draw(st.sampled_from(options))
            want = spec.step_model(self.model, action)
            got = spec.step_real(self.real, action)
            assert got == want, f"{spec.name}: {action!r}: program {got!r} model {want!r}"

        @invariant()
        def program_matches_model(self):
            assert spec.obs_real(self.real) == spec.obs_model(self.model)

        def teardown(self):
            self._stack.close()
            self._tmp.cleanup()

    case = Machine.TestCase
    case.settings = settings(max_examples=examples, stateful_step_count=steps, deadline=None)
    return case


_EVIDENCE: dict = {}


def note(sm_id: str, text: str, bound: str, label: str = "PROVED_BOUNDED") -> None:
    """Record evidence for an SM id; written to $SM_EVIDENCE_FILE (json) when that is set."""
    import json
    import os

    _EVIDENCE[sm_id] = {"label": label, "evidence": text, "bound": bound}
    target = os.environ.get("SM_EVIDENCE_FILE")
    if target:
        path = Path(target)
        try:
            data = json.loads(path.read_text())
        except Exception:
            data = {}
        data[sm_id] = _EVIDENCE[sm_id]
        path.write_text(json.dumps(data, indent=1, sort_keys=True))

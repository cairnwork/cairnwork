"""F04 (retry): the dispatch race and the attempt marker on verifier git processes.

* f89f0727a8 (#243): a cancel or supersede that lands between ``run_bound_task``'s read and its
  dispatch returns ``NOT_BOUND`` with a closed journal, never a raw InvalidStatusTransition;
* 8e1da67c6c (#102): every git process the verifier phase starts carries ``CAIRNWORK_ATTEMPT``,
  so a crash sweep finds it.

A parent that raises or lacks the mark is turned into an assertion failure by the helpers below.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path
from typing import Any
from unittest import mock

from f11_common import _need, _repo, _spec
from hypothesis import given, settings
from hypothesis import strategies as st

_FAST = settings(max_examples=25, deadline=None, report_multiple_bugs=False)


class _ChangeAfterRead:
    """The runner reads BOUND; the given status lands right after it."""

    def __init__(self, ledger: Any, status: str) -> None:
        self._ledger = ledger
        self._status = status

    def get(self, **kwargs: Any) -> Any:
        record = self._ledger.get(**kwargs)
        if record.status == "BOUND":
            self._ledger.set_status(record.task_id, self._status, expected_from="BOUND")
        return record

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ledger, name)


def _stores(root: Path, text: str = "x = 2\n") -> dict[str, Any]:
    from cairnwork.journal import Journal
    from cairnwork.notary import Notary
    from cairnwork.ownership import OwnershipLedger

    try:
        from cairnwork.workers import WorkerDefaults as base
    except ImportError:  # an older parent: a plain object is a worker
        base = object

    class Edit(base):  # type: ignore[valid-type, misc]
        def run(self, workdir: Path, task: Any) -> None:
            (workdir / "src" / "a.py").write_text(text)

    return {
        "ledger": OwnershipLedger(root / "own.sqlite"),
        "notary": Notary(root / "notary.sqlite"),
        "journal": Journal(root / "j.sqlite"),
        "worker": Edit(),
        "run_root": root / "runs",
    }


@_FAST
@given(st.sampled_from(["CANCELLED", "SUPERSEDED"]))
def test_a_status_change_between_read_and_dispatch_returns_not_bound(status: str) -> None:
    """The loser of the race reports NOT_BOUND, leaves no open DISPATCHED row, runs no worker."""
    pipeline = _need("cairnwork.pipeline")
    from cairnwork.ownership import OWNER

    with tempfile.TemporaryDirectory(prefix="f04y-race-") as temp:
        root = Path(temp)
        spec = _spec(_repo(root))
        stores = _stores(root)
        ledger = stores["ledger"]
        bound = ledger.bind(spec.idempotency_key, spec.request(), OWNER, spec.card_hash)
        task_id = bound.record.task_id
        stores["ledger"] = _ChangeAfterRead(ledger, status)
        try:
            result = pipeline.run_bound_task(spec, task_id, **stores)
        except Exception as exc:  # noqa: BLE001 - the parent leaked the transition error
            raise AssertionError(f"the race escaped as {type(exc).__name__}: {exc}") from None
        assert (result.status, result.reason, result.verified) == (status, "NOT_BOUND", False)
        assert ledger.get(task_id=task_id).status == status
        phases = [entry.phase for entry in stores["journal"].entries(task_id)]
        assert phases[-1] == "FINISHED", f"the journal was left open: {phases}"


@_FAST
@given(st.sampled_from(["x = 2\n", "x = 3\n", "y = 1\n"]))
def test_every_git_process_of_the_verifier_phase_carries_the_attempt_marker(text: str) -> None:
    """A git child started under the attempt's work directory must be findable by its marker."""
    pipeline = _need("cairnwork.pipeline")
    confined = _need("cairnwork.confined")
    seen: list[tuple[tuple[str, ...], dict[str, str]]] = []
    real = subprocess.run

    def spy(args: Any, *a: Any, **kw: Any) -> Any:
        if isinstance(args, (list, tuple)) and args and Path(str(args[0])).name == "git":
            seen.append((tuple(map(str, args)), dict(kw.get("env") or {})))
        return real(args, *a, **kw)

    with tempfile.TemporaryDirectory(prefix="f04y-mark-") as temp:
        root = Path(temp)
        spec = _spec(_repo(root))
        stores = _stores(root, text)
        with mock.patch.object(subprocess, "run", spy):
            result = pipeline.run_task(spec, **stores)
        assert result.attempt_id, "no attempt id"
    inside = [
        (argv, env)
        for argv, env in seen
        if any(f"{result.attempt_id}" in part and ".work" in part for part in argv)
    ]
    assert inside, "no git process of the verifier phase was observed"
    missing = [argv for argv, env in inside if env.get(confined.ATTEMPT_ENV) != result.attempt_id]
    assert not missing, f"git processes without the attempt marker: {missing[:2]}"

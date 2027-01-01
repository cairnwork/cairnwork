"""INV-B31: the attempt journal as a stateful system with process restarts.

Implicit rule: what ``record`` wrote is what any later ``Journal(path)`` reads, in order, per task,
whatever was opened or reopened in between; a refused write (second DISPATCHED, a bad phase, an
``uncomparable`` on a row that cannot carry it) adds nothing.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

import pytest
from _invb_common import pick
from hypothesis import strategies as st
from hypothesis.stateful import RuleBasedStateMachine, initialize, invariant, rule

from cairnwork.journal import PHASES, AlreadyDispatched, Journal

TASKS = ["t1", "t2"]


class JournalMachine(RuleBasedStateMachine):
    @initialize()
    def start(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.path = Path(self._tmp.name) / "journal.db"
        self.journal = Journal(self.path)
        self.model: dict[str, list[tuple[str, str, str, str]]] = {t: [] for t in TASKS}

    def teardown(self):
        self._tmp.cleanup()

    @rule(
        task=st.sampled_from(TASKS),
        phase=st.sampled_from(PHASES),
        detail=st.sampled_from(["", "FAILED", "COMPLETED"]),
    )
    def record(self, task, phase, detail):
        rows = self.model[task]
        if phase == "DISPATCHED" and any(r[1] == "DISPATCHED" for r in rows):
            with pytest.raises(AlreadyDispatched):
                self.journal.record(task, "a", phase, detail)
            return
        self.journal.record(task, "a", phase, detail)
        rows.append(("a", phase, detail, ""))

    @rule(
        task=st.sampled_from(TASKS),
        phase=st.sampled_from(PHASES),
        detail=st.sampled_from(["", "COMPLETED"]),
    )
    def record_uncomparable_where_it_is_not_allowed(self, task, phase, detail):
        if (phase, detail) == ("FINISHED", "FAILED"):
            return
        with pytest.raises(ValueError):
            self.journal.record(task, "a", phase, detail, uncomparable="X")

    @rule(task=st.sampled_from(TASKS))
    def record_unknown_phase(self, task):
        with pytest.raises(ValueError):
            self.journal.record(task, "a", "NOPE")

    @rule(task=st.sampled_from(TASKS), code=st.sampled_from(["NO_EVIDENCE", "TRUST"]))
    def finish_failed_without_evidence(self, task, code):
        self.journal.record(task, "a", "FINISHED", "FAILED", uncomparable=code)
        self.model[task].append(("a", "FINISHED", "FAILED", code))

    @rule()
    def reopen(self):
        self.journal = Journal(self.path)  # a restart: the constructor must not disturb rows

    @invariant()
    def reads_equal_the_model(self):
        for task in TASKS:
            got = [
                (e.attempt_id, e.phase, e.detail, e.uncomparable)
                for e in self.journal.entries(task)
            ]
            assert got == self.model[task]


TestJournalMachine = JournalMachine.TestCase
TestJournalMachine.settings = pick("invb_slow")

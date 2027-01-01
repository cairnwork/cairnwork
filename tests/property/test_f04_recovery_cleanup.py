"""F04 (retry): crash recovery removes every run directory a dead attempt left, and says so.

Each test pins one fix the first F04 file only touched by proximity:

* 4a6d1f323d (#171): the P2P run tags p, q, r are cleaned (run-dir tag split, one tag per example);
* 1fda276c7a (#1170): the probe tags c and o are cleaned too;
* 75a47dd9ec (#72): ``in_flight()`` counts only our rows, foreign rows are still reported;
* 518592013c (#31): the verifier account's own run root is cleaned, the verify log is kept;
* d5c3bdde7b (#173): a directory that cannot be removed is reported, never silently dropped;
* 299751af22 (#182): ``route recover`` with leftovers exits 4, not 3 (3 is UNKNOWN_TASK);

Only public entries present in every parent are used (``recover``, ``OwnershipLedger.in_flight``,
``route.main``, ``run_bound_task``); a missing optional field is read with ``getattr`` so the
parent fails on the assertion, not on an AttributeError.
"""

from __future__ import annotations

import contextlib
import inspect
import shutil
import tempfile
import types
from pathlib import Path
from typing import Any
from unittest import mock

from hypothesis import given, settings
from hypothesis import strategies as st

_HEX = st.text(alphabet="0123456789abcdef", min_size=16, max_size=16)
_FAST = settings(max_examples=25, deadline=None, report_multiple_bugs=False)


def _stores(base: Path) -> tuple[Any, Any, Any]:
    from cairnwork.journal import Journal
    from cairnwork.ownership import OwnershipLedger

    return OwnershipLedger(base / "ownership.sqlite"), object(), Journal(base / "journal.sqlite")


def _crashed(base: Path, attempt_id: str, run_root: Path) -> Any:
    """A task bound and dispatched under ``run_root`` whose runner died."""
    ledger, _notary, journal = _stores(base)
    record = ledger.bind("key", {"title": "crash"}, "cairnwork", "card").record
    journal.record(record.task_id, attempt_id, "DISPATCHED", str(run_root))
    ledger.set_status(record.task_id, "DISPATCHED")
    return record


def _recover(base: Path, run_root: Path, **kwargs: Any) -> list[Any]:
    from cairnwork.recovery import recover

    ledger, notary, journal = _stores(base)
    return recover(ledger=ledger, notary=notary, journal=journal, run_root=run_root, **kwargs)


def _hidden_dir(path: Path) -> None:
    (path / "tests").mkdir(parents=True)
    (path / "tests" / "test_hidden.py").write_text("x\n")


@_FAST
@given(_HEX, st.sampled_from(["p", "q", "r"]))
def test_recovery_removes_a_p2p_run_directory_of_every_p2p_tag(suffix: str, tag: str) -> None:
    """A SIGKILLed P2P run's directory (tag p, q or r) holds hidden tests and must not survive."""
    attempt = f"a{suffix}"
    with tempfile.TemporaryDirectory(prefix="f04y-tag-") as tmp:
        base = Path(tmp)
        runs = base / "runs"
        runs.mkdir()
        _crashed(base, attempt, runs)
        mine, other = runs / f"{attempt}-{tag}-v0", runs / f"b{suffix}-{tag}-v0"
        _hidden_dir(mine)
        _hidden_dir(other)
        _recover(base, runs)
        assert not mine.exists(), f"tag {tag}: the dead attempt's run directory was kept"
        assert other.exists(), "an unrelated attempt's directory was removed"


@_FAST
@given(_HEX, st.sampled_from(["c", "o"]))
def test_recovery_removes_a_conftest_probe_directory_of_either_probe_tag(
    suffix: str, tag: str
) -> None:
    """The P2P conftest probe uses tags c and o; recovery must clean both (#1170)."""
    attempt = f"a{suffix}"
    with tempfile.TemporaryDirectory(prefix="f04y-probe-") as tmp:
        base = Path(tmp)
        runs = base / "runs"
        runs.mkdir()
        _crashed(base, attempt, runs)
        mine = runs / f"{attempt}-{tag}-v0"
        _hidden_dir(mine)
        _recover(base, runs)
        assert not mine.exists(), f"probe tag {tag}: the dead attempt's directory was kept"


@_FAST
@given(st.lists(st.sampled_from(["cairnwork", "nexus-new"]), min_size=1, max_size=6))
def test_in_flight_counts_only_our_rows_and_recovery_still_reports_the_foreign_ones(
    owners: list[str],
) -> None:
    """Quiescence counts our rows only; a foreign row is reported (FOREIGN_OWNER), not settled."""
    with tempfile.TemporaryDirectory(prefix="f04y-inflight-") as tmp:
        base = Path(tmp)
        ledger, _notary, journal = _stores(base)
        ours: set[str] = set()
        foreign: set[str] = set()
        for index, owner in enumerate(owners):
            record = ledger.bind(f"k{index}", {"i": index}, owner, f"c{index}").record
            (ours if owner == "cairnwork" else foreign).add(record.task_id)
        assert {r.task_id for r in ledger.in_flight()} == ours, "in_flight() counted foreign rows"
        decisions = _recover(base, base / "runs")
        reported = {d.task_id for d in decisions if d.reason == "FOREIGN_OWNER"}
        assert reported == foreign
        assert all(ledger.get(task_id=t).status == "BOUND" for t in foreign)


class _Account:
    """A local stand-in for the verifier account's own run root (no sudo)."""

    def __init__(self, run_root: Path) -> None:
        self.run_root = run_root
        self.removed: list[Path] = []

    def exclusive(self) -> Any:
        return contextlib.nullcontext()

    def require_idle(self) -> None:
        return None

    def remove(self, path: Path) -> None:
        self.removed.append(Path(path))
        shutil.rmtree(path, ignore_errors=True)


@_FAST
@given(_HEX, _HEX)
def test_recovery_cleans_the_verifier_accounts_run_root_and_keeps_the_verify_log(
    suffix: str, other_suffix: str
) -> None:
    """The account's own run directories for the dead attempt go; the verify log stays."""
    attempt, other = f"a{suffix}", f"b{other_suffix}"
    with tempfile.TemporaryDirectory(prefix="f04y-acct-") as tmp:
        base = Path(tmp)
        runs, acct_root = base / "runs", base / "acct-runs"
        runs.mkdir()
        acct_root.mkdir()
        _crashed(base, attempt, runs)
        clone, work = acct_root / f"{attempt}-v-v0", acct_root / f"{attempt}-v-v0.work"
        verify = acct_root / f"{attempt}-v-v0.priv"
        base_run = acct_root / f"{attempt}-b-v0.priv"
        keep = acct_root / f"{other}-v-v0"
        for path in (clone, work, verify / "run", base_run / "run", keep):
            path.mkdir(parents=True)
        (verify / "verifier.log").write_text("evidence")
        account = _Account(acct_root)
        _recover(base, runs, verifier_account=account)
        assert not clone.exists() and not work.exists(), "the account's clone or checkout was kept"
        assert not base_run.exists(), "the account's base-test run was kept"
        assert (verify / "verifier.log").exists() and not (verify / "run").exists()
        assert keep.exists(), "another attempt's account directory was removed"
        assert clone in account.removed, "the account's own remove() was never asked"


@_FAST
@given(_HEX)
def test_a_directory_recovery_cannot_remove_is_reported_with_its_name(suffix: str) -> None:
    """A leftover is loud: the Decision counts it and names it; the settle still happens."""
    attempt = f"a{suffix}"
    with tempfile.TemporaryDirectory(prefix="f04y-left-") as tmp:
        base = Path(tmp)
        runs = base / "runs"
        runs.mkdir()
        record = _crashed(base, attempt, runs)
        stuck = runs / f"{attempt}-q-v0"
        _hidden_dir(stuck)
        log = base / "leftovers.jsonl"
        runs.chmod(0o500)  # nothing can be unlinked from the run root
        try:
            from cairnwork.recovery import recover

            has_log = "leftovers_log" in inspect.signature(recover).parameters
            kwargs = {"leftovers_log": log} if has_log else {}
            decisions = _recover(base, runs, **kwargs)
        finally:
            runs.chmod(0o700)
        (decision,) = decisions
        assert getattr(decision, "leftover_run_dirs", 0) >= 1, "a kept directory was not counted"
        assert stuck.name in getattr(decision, "detail", ""), "the kept directory was not named"
        assert decision.new_status == "FAILED"
        assert _stores(base)[0].get(task_id=record.task_id).status == "FAILED"
        assert stuck.name in log.read_text() if log.exists() else False, "no leftover log row"


@_FAST
@given(st.integers(min_value=0, max_value=5))
def test_route_recover_exits_4_for_leftovers_and_0_for_none_never_3(count: int) -> None:
    """Exit 3 means UNKNOWN_TASK; a recovery that left run directories is its own code, 4."""
    from cairnwork import route

    decision = types.SimpleNamespace(
        task_id="t1", attempt_id="a1", old_status="DISPATCHED", new_status="FAILED",
        reason="INTERRUPTED_AFTER_DISPATCHED", killed_processes=0, detail="",
        leftover_run_dirs=count, sweep_unavailable=False,
    )  # fmt: skip
    with tempfile.TemporaryDirectory(prefix="f04y-route-") as tmp:
        with mock.patch.object(route, "recover", return_value=[decision]):
            with contextlib.redirect_stdout(open("/dev/null", "w")):
                code = route.main(["--state", tmp, "recover"])
    assert code == (4 if count else 0), f"{count} leftovers exited {code}"

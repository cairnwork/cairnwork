"""Run existing (pass-to-pass) tests over a candidate next to the task's own verifiers (#117).

After the worker is done, for a task with deferred tests: select existing test files by the
state's ``p2p_selection`` mode (p2p_selection.py), run them on the BASE to find the tests that
pass there, then run exactly those on the judged commit as one more verifier (``p2p-<mode>``)
that Core must see pass. A test that already failed or was skipped on the base is not a
regression and is left out.
Failure paths, none of which can end VERIFIED:

* base run itself unclean: a process outlived it (``base-probe-survivors``) or it changed the
  checkout (``base-probe-mutated``; #285), so the candidate run would block on its leftover; or it
  left bytecode it may not supply (``base-probe-forged``, #481), so its outcomes prove nothing.
  UNCOMPARABLE (``P2P_BASE_PROBE_UNUSABLE``) in any mode, without trying a narrower one (weaker
  evidence than the configured one); a false FAILED becomes "no evidence", never VERIFIED;
* base probe times out, cannot report, or its report or log exceeds the size cap (a suite too
  large for one run, #184: ``base-probe-report-over-cap``, #481: ``base-probe-log-over-cap``), or
  a test's teardown failed there
  (#478: ``base-probe-teardown-error``; a shared fixture's error lands on whichever test runs
  last, so no test of that run can be trusted as a target), or it exits 1 with no failed test in
  the guard's record, in ``whole-suite``: degrade to
  ``module-dir`` once and say so in the record; when ``module-dir`` itself cannot be probed, or
  would run the same files again, or selects no test file at all, or none of its tests passes on
  the base, the task is UNCOMPARABLE (``P2P_BASE_PROBE_UNUSABLE``, #234: no evidence, never
  verified; a degraded probe never turns into "nothing to run"). A probe that worked but found no
  base-passing test is recorded (``targets: 0``, ``reason: none-pass``). A ``module-dir`` that
  selects nothing from a base with test files runs all of them (``fallback``) within the cap and
  budget, else UNCOMPARABLE ``P2P_NO_TARGETS`` (#793);
* targets keep the order the probe ran them in (#287): a test that passes on the base only after
  the tests before it (shared module state) is not judged in another order;
* a test file the test commit changes stays selected: its unchanged tests are bound like any other
  (p2p_nodes.py); the plan binds every base-passing node id, and a passed candidate run that did
  not run one of them is not a pass, without a re-run;
* the candidate run times out: not a pass, so Core says not verified;
* the candidate run fails only because a test failed (``VerifierRun.plain_failure``: no timeout,
  mutated checkout, surviving process or oversized log, and the guard reported a failed test):
  it is re-run once (flaky rule). A pass on the re-run is what Core sees, with the first run's
  failures and integrity signals in the rule (``rerun``) and ``p2p_rerun_passed`` set, so a
  clean pass and a pass after re-run differ in the record; a second failure is what Core sees.
  Any other failed run blocks as it is, without a re-run;
* the p2p verifier id clashes with an author verifier: REFUSED.

Before the worker starts (or, in a verify call without deferred tests, before the candidate's
verifiers), ``base_env_check`` probes the ``module-dir`` files on the unchanged base the same way;
a probe failure there is UNCOMPARABLE ``BASE_ENV_FAILED`` (environment, #234, #259); in a verify
call without deferred tests it applies only if the candidate also fails its own verifiers.

``p2p_time_budget_seconds`` bounds each run (probe, degraded probe, candidate run, re-run).
The rule actually used (``P2PPlan.rule``, a dict) goes into the p2p observation's artifact hash
(Core's record binds it), ``p2p-selection.json`` beside the verifier log, and the task result.
Core's notarisation contract is unchanged.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import sys
from dataclasses import dataclass
from pathlib import Path

import cairnwork_sandbox
from cairnwork.deferred_tests import BaseUncomparable, Comparison, deleted_of
from cairnwork.gitcmd import GitCommandError
from cairnwork.issue_task import test_target
from cairnwork.p2p_collect import OVER_BUDGET, collected_side, no_targets, under_roots, whole_base
from cairnwork.p2p_conftest import GOVERNS, check_overlay, complete, conftest_files
from cairnwork.p2p_links import base_tree
from cairnwork.p2p_nodes import clean as _clean
from cairnwork.p2p_nodes import passing_targets, require_nodes
from cairnwork.p2p_probe_log import probe_log_tail
from cairnwork.p2p_rejection import P2PRejected
from cairnwork.p2p_selection import DEFAULT_BUDGET_SECONDS, cap_note, name_rule, select_p2p_targets
from cairnwork.pytest_config import PytestConfigError, test_file_rule
from cairnwork.verifiers import VerifierRun, VerifierSpec, run_verifiers
from cairnwork.verify_context import VerifyContext


@dataclass(frozen=True)
class P2PPlan:
    rule: dict
    spec: VerifierSpec | None  # None: nothing to run (mode off, or no base-passing test)
    timeout: int = DEFAULT_BUDGET_SECONDS
    nodes: tuple[str, ...] = ()  # base-passing node ids each candidate run must pass

    @property
    def note(self) -> str:
        """What is bound into the observation's artifact hash."""
        return json.dumps(self.rule, sort_keys=True)


def _base_tests(task, exclude: frozenset[str], strict=True) -> tuple[str, ...]:
    """Base test files under the roots that are plain targets and match python_files (#956)."""
    try:
        target, is_test = test_target(task.test_roots), test_file_rule(task.repo, task.base_commit)
        raw, links = base_tree(task, exclude, strict)  # #1000: a symlink under a root is doubt
        paths = [p for p in under_roots(raw, task.test_roots) if p not in exclude and is_test(p)]
        odd = [p for p in paths if not target.fullmatch(p)] + links  # #930, #997: no exemption
    except (GitCommandError, PytestConfigError) as exc:
        raise P2PRejected("P2P_BASE_UNREADABLE", str(exc)) from exc
    if odd and strict:  # #930: never dropped silently (fail closed); #956: env check only
        detail = f"{len(odd)} base test file(s) no target can name, e.g. {_clean(odd[0])}"
        raise BaseUncomparable(Comparison("UNCOMPARABLE", "P2P_BASE_UNTARGETABLE", detail))
    return tuple(sorted(p for p in paths if target.fullmatch(p)))  # #956: env check keeps the rest


UNCLEAN = ("base-probe-survivors", "base-probe-mutated", "base-probe-forged")  # never degraded


def _probe(task, files, result, ctx: VerifyContext, budget, tag="p"):
    """Per-test outcomes of ``files`` on the base, or (None, reason) when the run is unusable."""
    run_id, spec = f"{result.attempt_id}-{tag}", VerifierSpec("p2p-probe", files)
    runs = run_verifiers(ctx, task.base_commit, (spec,), run_id, timeout=budget)
    run = runs[0]
    reason = None
    if run.forged:  # #481: bytecode the run may not supply may be what made its tests pass
        reason = UNCLEAN[2]  # first: a timeout or a cap does not cause it, so it is never masked
    elif run.timed_out:  # before survivors and mutated: the timeout's own kill can cause both
        reason = "base-probe-timeout"
    elif run.survivors:  # the base leaves a process (or cannot tell): the candidate run would too
        reason = UNCLEAN[0]
    elif run.mutated:  # the base's own tests write into the checkout: same for the candidate
        reason = UNCLEAN[1]
    elif run.report_too_big or run.log_too_big:  # #184, #481: too large a suite for one run
        reason = f"base-probe-{'report' if run.report_too_big else 'log'}-over-cap"
    elif run.teardown_errors:  # #478: a shared fixture's error lands on whichever test runs last
        reason = "base-probe-teardown-error"
    elif run.returncode not in (0, 1) or not run.outcomes:
        reason = "base-probe-failed"
    elif run.returncode == 1 and "failed" not in run.outcomes.values():  # #478: not in the record
        reason = "base-probe-failed"
    elif not complete(run):  # #929: an early stop leaves collected base tests unrun, so unbound
        reason = "base-probe-incomplete"
    try:  # #331: the operator sees why the probe was unusable
        if reason is not None:
            # #1727: with a test commit the run is hidden; the base output can carry its text
            tail = (
                "(tail withheld, hidden run)" if task.test_commit else probe_log_tail(run.log_path)
            )
            result.logs.append(f"p2p base probe {tag}: {reason}, rc={run.returncode}: {tail}")
    finally:
        for r in runs:  # base evidence is not for Core
            shutil.rmtree(Path(r.log_path).parent, ignore_errors=True)
    if reason is not None:
        return None, reason
    return run.outcomes, ""


def plan_p2p(task, specs, test_files, mode, budget, result, ctx: VerifyContext) -> P2PPlan:
    """Select and probe; see the module docstring. In a base test file among ``test_files`` (the
    deferred tests), only the tests the test commit does not change are P2P tests."""
    rule: dict = {"configured": mode, "applied": mode, "budget_seconds": budget, "degraded": ""}
    forced = conftest_files(task, test_files, mode, _base_tests)  # #798
    if mode == "off":
        return P2PPlan(rule, None, budget)
    existing = _base_tests(task, frozenset(deleted_of(test_files)))  # #361; #798: not deleted ones
    tried: tuple[str, ...] | None = None
    is_test = name_rule(task.repo, task.base_commit)  # #870
    for applied in (mode, "module-dir") if mode == "whole-suite" else (mode,):
        files = select_p2p_targets(task.allowed_files, existing, task.test_roots, applied, is_test)
        files = tuple(sorted({*files, *forced}))  # #798: the files a test commit's conftest governs
        rule |= {"applied": applied, "selected_files": len(files)}
        rule |= cap_note(task.allowed_files, existing, task.test_roots, applied, is_test)  # #333
        if not files and rule["degraded"]:  # #117 F1: a failed probe is not "nothing to run"
            raise _unusable(rule, "no module-dir test to fall back on")
        if not files and existing:  # #793 Step 3: the whole base, or UNCOMPARABLE, never silent
            files = whole_base(rule, existing)
        if not files:  # no test file under the roots at all
            return P2PPlan(rule | {"targets": 0}, None, budget)
        if files == tried:  # the narrower mode would run the same files again
            raise _unusable(rule, "module-dir selects the same files" + GOVERNS * bool(forced))
        outcomes, why = _probe(task, files, result, ctx, budget, tag="p" if tried is None else "m")
        if rule.get("fallback") and why in OVER_BUDGET:  # the whole base does not fit the budget
            raise no_targets(rule, existing, why)
        if why in UNCLEAN:  # #285: no narrower mode, whatever was configured
            detail = f"{rule['degraded']}; " * bool(rule["degraded"]) + f"{why} in {applied} mode"
            raise BaseUncomparable(Comparison("UNCOMPARABLE", "P2P_BASE_PROBE_UNUSABLE", detail))
        if outcomes is not None:  # #793: removed and changed tests from what pytest collected
            side = collected_side(task, files, outcomes, test_files, ctx, budget, result.attempt_id)
            check_overlay(task, test_files, files, outcomes, side, result, ctx, budget)  # #798
            selection = passing_targets(outcomes, side.changed_files, side.changed)
            plan = _plan(specs, rule | side.note(), selection, budget)
            if plan.spec is None and rule["degraded"]:  # G1: and none passes on the base
                raise _unusable(rule, "no module-dir test passes on the base")
            return plan
        rule["degraded"], tried = why, files
    raise _unusable(rule, f"in {rule['applied']} mode" + GOVERNS * bool(forced))  # #915


def _unusable(rule: dict, why: str) -> BaseUncomparable:
    """A failed base probe: no evidence about the base, so UNCOMPARABLE, not a refusal (#234)."""
    cut = rule.get("capped_dirs")  # #333: a cut is named, so "nothing to run" is never silent
    detail = f"{rule['degraded']}; {why}" + (f"; capped: {', '.join(cut)}" if cut else "")
    detail += f" (over {rule['cap']} test files)" if cut else ""
    return BaseUncomparable(Comparison("UNCOMPARABLE", "P2P_BASE_PROBE_UNUSABLE", detail))


def _plan(specs, rule, selection, budget) -> P2PPlan:
    targets, nodes, left = selection
    digest, bound = (hashlib.sha256("\n".join(x).encode()).hexdigest() for x in (targets, nodes))
    rule = rule | {"targets": len(targets), "targets_sha256": digest, "nodes": len(nodes),
                   "nodes_sha256": bound}  # fmt: skip
    rule |= {"changed_by_test_commit": left} if left else {}
    if not targets:  # the probe worked but no unchanged test passed on the base: said (#793)
        return P2PPlan(rule | {"reason": "none-pass"}, None, budget)
    verifier_id = f"p2p-{rule['applied']}"
    if verifier_id in {spec.verifier_id for spec in specs}:
        raise P2PRejected("P2P_VERIFIER_ID_CLASH", verifier_id)  # check_task refuses first (#644)
    return P2PPlan(rule, VerifierSpec(verifier_id, targets), budget, nodes)


def run_plan(
    plan: P2PPlan, task, judged: str, result, ctx: VerifyContext
) -> tuple[tuple[VerifierRun, ...], dict]:
    """The base-passing tests on the judged commit, and the rule actually used. A run that fails
    without timing out is re-run once; Core sees the re-run, whose note records the first run's
    failures (``rerun``), so a flaky pass is not blocking but is bound into the record."""
    if plan.spec is None:
        return (), plan.rule
    run, gone = _checked(plan, plan.note, task, judged, result, ctx, "q")
    if run.observation.passed or not run.plain_failure:  # timeout, mutation, survivors...: block
        return (run,), plan.rule | gone
    failing = sorted(_clean(n) for n, outcome in run.outcomes.items() if outcome != "passed")
    first = {"failed": failing, "returncode": run.returncode, "timed_out": run.timed_out,
             "mutated": list(run.mutated), "survivors": run.survivors, "ran": run.ran}  # fmt: skip
    rule = plan.rule | {"rerun": first}
    note = json.dumps(rule, sort_keys=True)
    run, gone = _checked(plan, note, task, judged, result, ctx, "r")
    # Not in the note: the flag is the re-run's outcome, which the note is hashed before.
    return (run,), rule | gone | {"p2p_rerun_passed": bool(run.observation.passed)}


def _checked(plan, note, task, judged, result, ctx: VerifyContext, tag):
    """One candidate run held to the plan's node ids, and ``missing`` for the record when it lacks
    any (bounded; not in the note, which is hashed before the run)."""
    run = _run_once(plan.spec, plan, note, task, judged, result, ctx, tag)
    run, missing = require_nodes(plan.nodes, run)
    return run, {"missing": [_clean(n) for n in missing[:50]]} if missing else {}


def _run_once(spec, plan, note, task, judged, result, ctx: VerifyContext, tag) -> VerifierRun:
    run_id, t = f"{result.attempt_id}-{tag}", plan.timeout
    (run,) = run_verifiers(ctx, judged, (spec,), run_id, timeout=t, note=note, label_candidate=True)
    try:
        (Path(run.log_path).parent / "p2p-selection.json").write_text(note)
    except OSError:
        pass  # the hash already binds the rule
    return run


ENV_FAILED = "BASE_ENV_FAILED"


def base_env_check(task, result, ctx: VerifyContext, *, without_tests=False, key_repo=None) -> None:
    """Before the worker starts (#234): can the unchanged base run its own existing tests at all?
    For a task that will be probed after the worker (deferred tests, P2P not off), or with
    ``without_tests`` a verify call without deferred tests (#259; ``key_repo``: the repository it
    was cloned from, which keys the marker in place of ``task.repo``), the module-dir selection of
    existing base tests is probed now, the same way (``_probe``): forged bytecode, a timeout, a
    surviving process, a mutated checkout (#285), a report or log over the cap, an exit other than
    0 or 1, no recorded outcome, a teardown error or an exit 1 with no failed test (#478) raises
    UNCOMPARABLE ``BASE_ENV_FAILED``. On a dispatch, no worker quota is spent on a base that gives
    no evidence. Failing tests are fine (the base has the bug). Nothing from the test commit is
    read. A pass is remembered per repository, base, files, import paths, budget, verifier
    account and interpreter (``_env_fingerprint``) as a regular file in ``base-env-ok/`` in the run
    root, so only the first check of that base pays; the marker can only skip this check, never
    make anything pass. A verify call without deferred tests has no later base run, so an
    environment that broke after a recorded pass in a way the key misses shows up there as a
    candidate failure again, as before #259."""
    if task.p2p_mode == "off" or not (task.test_commit or without_tests):
        return
    try:
        existing = _base_tests(task, frozenset(), strict=not without_tests)  # #956
    except P2PRejected as exc:
        raise _env_failed(str(exc)) from exc
    rule = name_rule(task.repo, task.base_commit)
    files = select_p2p_targets(task.allowed_files, existing, task.test_roots, "module-dir", rule)
    if not files:  # nothing to probe now; the steps after the worker decide, as before
        return
    python = ctx.python or getattr(ctx.account, "python", None) or sys.executable
    account = getattr(ctx.account, "user", "")
    fingerprint = _env_fingerprint(python)  # None: something unreadable, no marker either way
    repo = task.repo if key_repo is None else key_repo
    key = [str(Path(repo).resolve()), task.base_commit, files, task.import_paths,
           task.p2p_budget, python, account, fingerprint]  # fmt: skip
    digest = hashlib.sha256(json.dumps(key).encode()).hexdigest()
    marker = Path(ctx.run_root) / "base-env-ok" / digest if fingerprint is not None else None
    if marker is not None and _is_pass_marker(marker):
        return
    outcomes, why = _probe(task, files, result, ctx, task.p2p_budget, tag="e")
    if outcomes is None and not (without_tests and why == "base-probe-incomplete"):  # #956
        # #262: name the cause when no sandbox backend exists
        if why == "base-probe-failed" and cairnwork_sandbox.select() is None:
            why += " (no-sandbox: no usable sandbox backend, so nothing ran)"
        raise _env_failed(f"{why}: {len(files)} existing test file(s) near the change")
    if marker is None or outcomes is None:  # #956: an early stop is no pass to remember
        return
    try:  # an unwritten marker only means the next dispatch probes again
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.close(os.open(marker, os.O_CREAT | os.O_WRONLY | os.O_NOFOLLOW, 0o600))
    except OSError:
        pass


def _is_pass_marker(marker: Path) -> bool:
    """Only a regular file of ours counts: not a symlink (dangling or not), directory or another
    uid's file. Anything else, or an error, means probe again."""
    try:
        info = marker.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()


class _Unreadable(Exception):
    """A part of the interpreter's fingerprint could not be read: no marker is read or written."""


def _stat(path: str) -> list:
    try:
        info = os.stat(path)
    except OSError as exc:  # e.g. under the verifier account's home
        raise _Unreadable(path) from exc
    return [info.st_mtime_ns, info.st_size]


def _small_file(path: str) -> list:
    """A regular file's first 4 KiB and stat, or "absent"; anything else (a FIFO, a symlink, even
    a dangling one, a directory, no permission) is unreadable. Opened non-blocking, never
    following a link."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return ["absent"]
    except OSError as exc:
        raise _Unreadable(path) from exc
    if not stat.S_ISREG(info.st_mode):
        raise _Unreadable(path)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:  # swapped for something else after the lstat: still not a regular file
            opened = os.fstat(fd)  # the metadata of the file actually read
            if not stat.S_ISREG(opened.st_mode):
                raise _Unreadable(path)
            data = os.read(fd, 4096)
        finally:
            os.close(fd)
    except OSError as exc:
        raise _Unreadable(path) from exc
    return [data.decode(errors="replace"), opened.st_mtime_ns, opened.st_size]


def _sites(venv: str) -> list:
    """Each lib/python*/site-packages and its stat (its mtime changes when a package is added or
    removed); a lib directory or site-packages that exists but cannot be read is unreadable."""
    lib = os.path.join(venv, "lib")
    try:
        names = sorted(n for n in os.listdir(lib) if n.startswith("python"))
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise _Unreadable(lib) from exc
    out = []
    for name in names:
        site = os.path.join(lib, name, "site-packages")
        if os.path.lexists(site) or not os.access(os.path.join(lib, name), os.X_OK):
            out.append([site, _stat(site)])
    return out


def _env_fingerprint(python: str) -> list | None:
    """What the verifier interpreter is, by stat and small reads only (it is never run here): the
    real binary, the venv's pyvenv.cfg (its text holds the version) and each site-packages
    directory; for Cairnwork's own interpreter also sys.version and the real sys.prefix. None when
    any part cannot be read: then no marker is read or written, and every dispatch probes."""
    venv = os.path.dirname(os.path.dirname(os.path.abspath(python)))
    real = os.path.realpath(python)
    try:
        parts = [real, _stat(real), _small_file(os.path.join(venv, "pyvenv.cfg")), _sites(venv)]
    except _Unreadable:
        return None
    own = (
        [sys.version, os.path.realpath(sys.prefix)]
        if real == os.path.realpath(sys.executable)
        else []
    )
    return [*parts, own]


def _env_failed(detail: str) -> BaseUncomparable:
    return BaseUncomparable(Comparison("UNCOMPARABLE", ENV_FAILED, f"unchanged base: {detail}"))


def p2p_for(task, specs, test_files, result, ctx: VerifyContext) -> P2PPlan | None:
    """The P2P plan of a task with deferred tests (p2p.py), computed once the worker is done."""
    if not task.test_commit:
        return None
    return plan_p2p(task, specs, test_files, task.p2p_mode, task.p2p_budget, result, ctx)

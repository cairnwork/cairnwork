"""Run or resume one local worker episode (#88) and append its corpus line.

    python -m experimental.local_worker.cli run --task task.json \\
        --checkout /Users/Shared/cairnwork-worker/local-runs/<32 hex>/checkout \\
        --out ~/.local/state/cairnwork-88/episodes --model <served model id> --context-cap 65536 \\
        --canary-report <out>/canary/local-worker-canary-worker-<stamp>.json [--arm L0 --seed 0]
    python -m experimental.local_worker.cli resume --parent-transcript \\
        <out>/private/<episode_id>/transcript.json [--cut-turn N] [--plan <out>/plans/x.txt] \\
        --task task.json --checkout <a FRESH run root>/checkout ... --arm A --seed 1000
    (either one) [--write-path <repo-relative file or directory>]...: the K arm's write scope

With --write-path, write_file and edit_file outside those entries are refused (write_scope.py);
the manifest then carries write_scope_rule and each line its write_scope. A resume must repeat the
parent's entries.

With --allow-untracked PATH or --allow-untracked-glob GLOB (repeatable, #261), untracked or ignored
files and empty directories the harness laid down under those entries do not refuse the start
(untracked_allow.py); the manifest then carries untracked_allow (paths, globs, rule) and the
transcript the base entries it let through. A resume must repeat the parent's list, and its fresh
base must have the parent's base entries exactly.

Before anything runs: the canary report is bound (corpus_io.verify_canary), the server must list
the requested model, and the manifest is created or must match. A resume starts from a fresh run
root (its name is neither the parent's checkout_id nor any checkout_id already in a corpus file
under --out) whose checkout must be clean at the parent's base sha; the prefix stops just before
the parent's cut turn, so the tree there is base by construction (Plan v2 point 5). Ignored files:
the status query lists them (--ignored=matching), so an ignored artifact that run_tests writes into
the checkout is itself a tree change and sets the cut; none lies before it. What run_tests left
before the cut outside the checkout (<run_root>/tmp, its HOME and TMPDIR) is not recreated in the
fresh run root. Exit 0 after the line is written (whatever the episode's exit reason), 2 when a
check refused the start. With --clean-run-root (off by default) the run root is deleted after the
line, its small result files aside (run_root_cleanup.py, #677; --runs names the runs directory).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import secrets
import signal
import sys
import time
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from experimental.local_worker import corpus_io, run_root_cleanup, untracked_allow, write_scope
from experimental.local_worker.agent import (
    AgentLoop,
    Limits,
    RefusedStart,
    Settings,
    Task,
    initial_messages,
)
from experimental.local_worker.agent_protocol import (
    RUN_TESTS_ARGS,
    TOOLS_ABSENT,
    system_prompt,
    tool_names,
    tool_schemas,
)
from experimental.local_worker.cuts import CUT_DEFINITION
from experimental.local_worker.endpoint import DEFAULT_URL, EndpointError, LoopbackEndpoint
from experimental.local_worker.episode import (
    NULL_RULE,
    PARENT_FIELDS,
    SCHEMA_VERSION,
    TOKENS_ACCUM_FORMULA,
    WALL_TIME_RULE,
    LoopOutcome,
    build_record,
    parent_prefix,
)
from experimental.local_worker.run_root_reclaim import add_cli_option, reclaim_for_episode
from experimental.local_worker.tools import WorkerTools

DEFAULT_OUT = Path.home() / ".local/state/cairnwork-88/episodes"


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def build_manifest(a: argparse.Namespace, limits: Limits, endpoint: str) -> dict:
    return {
        "schema": MANIFEST_SCHEMA,
        "episode_schema_version": SCHEMA_VERSION,
        "harness_version": corpus_io.harness_version(),
        "model_name": a.model,
        "endpoint": endpoint,
        "server_model_id": a.model,  # confirmed listed by the server's /models
        "limits": asdict(limits),
        "temperature": a.temperature,
        "reasoning_effort": a.reasoning_effort,
        **({"top_p": a.top_p} if a.top_p is not None else {}),
        **({"top_k": a.top_k} if a.top_k is not None else {}),
        **({"enable_thinking": True} if a.enable_thinking else {}),
        "tools": list(tool_names(a.search_tool)),
        "tools_absent": [] if a.search_tool else list(TOOLS_ABSENT),
        "search_tool": a.search_tool,  # the guards' numbers are in "limits" (guards.py)
        "run_tests_command": ["pytest", "-p", "no:cacheprovider", *RUN_TESTS_ARGS, "<targets>"],
        "worker_prompt_sha256": _sha(system_prompt(a.search_tool)),
        "tool_schemas_sha256": _sha(json.dumps(tool_schemas(a.search_tool), sort_keys=True)),
        "null_rule": NULL_RULE,
        "tokens_accum_formula": TOKENS_ACCUM_FORMULA,
        "wall_time_rule": WALL_TIME_RULE,
        "cut_definition": CUT_DEFINITION,
        "canary": a.canary_binding,
        "created_at": datetime.now(UTC).isoformat(),
        # only with --write-path: a corpus is all scoped or all not (the manifest is frozen)
        **({"write_scope_rule": write_scope.WRITE_SCOPE_RULE} if a.write_scope else {}),
        # only with --allow-untracked[-glob] (#261): the start allow-list, the same for every arm
        **({"untracked_allow": a.untracked_allow.manifest()} if a.untracked_allow.active else {}),
    }


MANIFEST_SCHEMA = corpus_io.MANIFEST_SCHEMA


def _off_or_int(value: str) -> int | None:
    return None if value == "off" else int(value)


def resume_prefix(parent: dict, cut_turn: int | None) -> tuple[list[dict], int, float]:
    """(messages before the cut turn's model reply, cut turn index, its start in seconds).

    The resumed run's clock starts at that start (wall_clock_seconds includes it; its
    own_wall_seconds does not). Ignored artifacts in the checkout cannot precede the cut (status
    lists ignored files, so creating one is the cut); what run_tests left before the cut outside
    the checkout (<run_root>/tmp) is not recreated in the fresh run root."""
    cut = parent["record"]["first_edit_cut"]
    if cut["cut_status"] == "UNOBSERVED":  # Codex B7: an unknown tree is no clean prefix
        raise corpus_io.InputRefused("the parent's tree was not observed before any cut")
    limit: int | None = cut["cut_turn_index"] if cut["cut_status"] == "CUT" else None
    chosen = cut_turn if cut_turn is not None else limit
    if chosen is None:
        raise corpus_io.InputRefused("the parent has no cut: pass --cut-turn")
    if limit is not None and chosen > limit:
        raise corpus_io.InputRefused(f"turn {chosen} is after the cut ({limit}): tree not base")
    turn = next((t for t in parent["turns"] if t["index"] == chosen), None)
    if turn is None or turn["assistant_msg_index"] < 0:
        raise corpus_io.InputRefused(f"the parent has no turn {chosen}")
    return parent["messages"][: turn["assistant_msg_index"]], chosen, float(turn["t_start"])


def transcript(eid: str, task: Task, messages: list, out: LoopOutcome, loop: AgentLoop) -> dict:
    turns, scope = [], loop.settings.write_scope
    for t in out.turns:
        row = {k: v for k, v in asdict(t).items() if k != "tree"}
        row["tree"] = None if t.tree is None else {"head": t.tree.head, "entries": t.tree.entries}
        turns.append(row)
    allow = loop.settings.untracked_allow
    extra = {"untracked_allow": _allow_record(allow, out.base)} if allow.active else {}
    return {
        **extra,
        "episode_id": eid,
        "task": asdict(task),
        "messages": messages,
        "turns": turns,
        "abort_detail": loop.abort_detail,
        # The late signal count is sampled here; it is not a corpus field (NB8).
        "late_signals": loop.late_signals,
        "write_scope": None if scope is None else list(scope),  # the entries, unredacted
    }


def _allow_record(allow: untracked_allow.UntrackedAllow, base: Any) -> dict:
    """The transcript's allow-list and the base entries it let through (a resume must match)."""
    return {"paths": list(allow.paths), "globs": list(allow.globs), "base": list(base.entries)}


def _prepare(a: argparse.Namespace) -> dict[str, Any]:
    out_dir = a.out.expanduser().resolve()
    checkout = a.checkout.resolve()
    if checkout.name != "checkout":
        raise corpus_io.InputRefused("--checkout must be <run_root>/checkout")
    task = corpus_io.load_task(a.task)
    a.write_scope = write_scope.normalize(a.write_path)
    a.untracked_allow = untracked_allow.build(a.allow_untracked, a.allow_untracked_glob)
    if not corpus_io.ID_RE.fullmatch(a.arm):
        raise corpus_io.InputRefused(f"--arm must match {corpus_io.ID_RE.pattern}")
    # with an allow-list the digest query runs: only this repository's wrapper has it (#261)
    if a.untracked_allow.active:
        a.canary_binding = corpus_io.verify_canary(a.canary_report, out_dir, require_current=True)
    else:
        a.canary_binding = corpus_io.verify_canary(a.canary_report, out_dir)
    endpoint = LoopbackEndpoint(a.endpoint)
    ids = endpoint.models(time.monotonic() + 30)
    if a.model not in ids:
        raise corpus_io.InputRefused(f"the server does not list model {a.model!r}: {ids}")
    limits = Limits(
        context_cap=a.context_cap,
        max_steps=a.max_steps,
        max_wall_seconds=a.max_wall_seconds,
        cut_seconds=a.cut_seconds,
        tool_cap_seconds=a.tool_cap_seconds,
        max_completion_tokens=a.max_completion_tokens,
        context_window=a.context_window,
        repeat_hint_at=_off_or_int(a.repeat_hint_at),
        repeat_stop_at=a.repeat_stop_at,
        repeat_requires_unchanged_tree=a.repeat_requires_unchanged_tree == "true",
        invalid_call_limit=a.invalid_call_limit,
        read_page_lines=_off_or_int(a.read_page_lines),
        read_page_bytes=_off_or_int(a.read_page_bytes),
        max_output_bytes=a.max_output_bytes,
    )
    manifest_sha = corpus_io.prepare_manifest(out_dir, build_manifest(a, limits, endpoint.url))
    return dict(
        out_dir=out_dir,
        run_root=checkout.parent,
        task=task,
        endpoint=endpoint,
        limits=limits,
        manifest_sha=manifest_sha,
    )


def _episode_id(a: argparse.Namespace, task: Task) -> str:
    model = "".join(c if c.isalnum() else "_" for c in a.model)[:40]
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S")
    return f"ep_{stamp}_{model}_{task.task_id}_{a.arm}_s{a.seed}_{secrets.token_hex(3)}"


def _same_binding(
    parent: dict,
    task: Task,
    manifest_sha: str,
    scope: tuple[str, ...] | None,
    allow: untracked_allow.UntrackedAllow,
) -> None:
    """Codex review of #239, B6: a resume continues the same task under the same configuration.
    The task (id, repo, prompt, public targets) must equal the parent's, and so must the manifest
    (model, endpoint, limits, temperature, top_p, top_k, enable_thinking, tools, prompts,
    harness version), and so must the write
    scope (the parent transcript's unredacted entries); the base sha is
    pinned by run(expected_base=...) and the run root must be fresh (checked by the caller)."""
    want = {**asdict(task), "public_tests": list(task.public_tests)}
    got = {**parent["task"], "public_tests": list(parent["task"].get("public_tests", ()))}
    if got != want:
        diff = sorted(k for k in want.keys() | got.keys() if want.get(k) != got.get(k))
        raise corpus_io.InputRefused(f"the parent episode is for another task: {diff} differ")
    if parent["record"]["manifest_sha256"] != manifest_sha:
        raise corpus_io.InputRefused("the parent ran under another manifest (model or limits)")
    if parent.get("write_scope") != (None if scope is None else list(scope)):
        raise corpus_io.InputRefused("the parent ran under another write scope (--write-path)")
    got_allow = parent.get("untracked_allow") or {}
    got = (list(got_allow.get("paths", [])), list(got_allow.get("globs", [])))
    if got != (list(allow.paths), list(allow.globs)):
        raise corpus_io.InputRefused("the parent ran under another --allow-untracked list")


def _settings(a: argparse.Namespace, limits: Limits) -> Settings:
    return replace(
        Settings(
            a.model, limits, a.seed, a.temperature, a.write_scope, a.search_tool, a.untracked_allow
        ),
        reasoning_effort=a.reasoning_effort,
        top_p=a.top_p,
        top_k=a.top_k,
        enable_thinking=a.enable_thinking,
    )


def run_episode(a: argparse.Namespace, resume: bool) -> int:
    p = _prepare(a)
    reclaim_for_episode(a.runs, a.reclaim_older_than_hours, p["run_root"])
    task: Task = p["task"]
    messages = initial_messages(task, a.search_tool)
    first_turn, offset, expected_base, parent_id = 0, 0.0, None, None
    plan_sha, prefix = None, dict.fromkeys(PARENT_FIELDS)
    if resume:
        parent = corpus_io.load_transcript(a.parent_transcript, p["out_dir"])
        _same_binding(parent, task, p["manifest_sha"], a.write_scope, a.untracked_allow)
        if a.untracked_allow.active:  # the fresh base must have the parent's base entries
            base = tuple(parent["untracked_allow"]["base"])
            a.untracked_allow = replace(a.untracked_allow, expected=base)
        if parent["record"]["resume_parent_episode_id"] is not None:
            raise corpus_io.InputRefused("resume from a fresh (L0) episode, not from a resume run")
        root = p["run_root"].name
        used = corpus_io.used_checkouts(p["out_dir"]) | {parent["record"]["checkout_id"]}
        if root in used:
            raise corpus_io.InputRefused(f"resume needs a fresh run root; {root} was used before")
        messages, first_turn, _ = resume_prefix(parent, a.cut_turn)
        prefix = parent_prefix(parent["turns"], first_turn)
        offset = prefix["parent_pre_cut_wall_seconds"]  # the line's own number: one arithmetic
        p["limits"].resume_budget(offset)  # RefusedStart before any directory or tool call
        expected_base, parent_id = parent["record"]["base_sha"], parent["episode_id"]
        if a.plan:
            plan = corpus_io.load_plan(a.plan, p["out_dir"])
            plan_sha = _sha(plan)
            messages.append({"role": "user", "content": plan})
    eid = _episode_id(a, task)
    priv = corpus_io.private_dir(p["out_dir"], eid)
    tools = WorkerTools(p["run_root"], priv / "calls.jsonl", mode="worker")
    settings = _settings(a, p["limits"])
    loop = AgentLoop(tools, p["endpoint"], task, settings)
    meta = {
        "episode_id": eid,
        "task_id": task.task_id,
        "repo": task.repo,
        "model_name": a.model,
        "harness_version": corpus_io.harness_version(),
        "checkout_id": p["run_root"].name,
        "arm": a.arm,
        "seed": a.seed,
        "resume_parent_episode_id": parent_id,
        "resume_cut_turn_index": first_turn if resume else None,
        "plan_sha256": plan_sha,
        **prefix,
        "endpoint": p["endpoint"].url,
        "manifest_sha256": p["manifest_sha"],
        "canary_report_sha256": a.canary_binding["report_sha256"],
    }
    # None without --clean-run-root, or for a root not directly under --runs (then never touched)
    claim = run_root_cleanup.claim(p["run_root"], a.runs, eid) if a.clean_run_root else None
    previous = {s: signal.signal(s, loop.interrupt) for s in (signal.SIGTERM, signal.SIGINT)}
    written = False
    try:
        out = loop.run(
            messages, first_turn=first_turn, elapsed_offset=offset, expected_base=expected_base
        )
        meta["server_model_id"] = next((t.server_model for t in out.turns if t.server_model), None)
        record = build_record(meta, out, p["limits"].cut_seconds, settings.write_scope)
        private = transcript(eid, task, messages, out, loop)
        private["record"] = record
        corpus_io.write_private_json(priv, "transcript.json", private)
        path = corpus_io.episodes_path(p["out_dir"], a.dataset, a.model, a.split)
        line_sha = corpus_io.append_episode(path, record, p["out_dir"])
        print(f"LOCAL_WORKER_EPISODE {out.exit_reason} {eid} {path} line_sha256={line_sha}")
        written = True
    finally:
        run_root_cleanup.finish(claim, a.runs, written)
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    if loop.deferred is not None:  # e.g. SystemExit during the run: raised once the line exists
        raise loop.deferred
    return 0


def parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Local worker agent loop and episode recorder (#88).")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("run", "resume"):
        sp = sub.add_parser(name)
        sp.add_argument("--task", type=Path, required=True)
        sp.add_argument("--checkout", type=Path, required=True)
        sp.add_argument("--out", type=Path, default=DEFAULT_OUT)
        sp.add_argument("--model", required=True)
        sp.add_argument("--context-cap", type=int, required=True)
        sp.add_argument("--canary-report", type=Path, required=True)
        sp.add_argument("--endpoint", default=DEFAULT_URL)
        sp.add_argument("--dataset", default="cairnwork")
        sp.add_argument("--split", default="pilot")
        sp.add_argument("--arm", default="L0" if name == "run" else "A")
        sp.add_argument("--seed", type=int, default=None)
        sp.add_argument("--reasoning-effort", choices=("low", "medium", "high"), default=None)
        sp.add_argument("--temperature", type=float, default=0.0)
        sp.add_argument("--top-p", type=float, default=None)
        sp.add_argument("--top-k", type=int, default=None)
        sp.add_argument("--enable-thinking", action="store_true")
        sp.add_argument("--max-steps", type=int, default=40)
        sp.add_argument("--max-wall-seconds", type=float, default=1800.0)
        sp.add_argument("--cut-seconds", type=float, default=900.0)
        sp.add_argument("--tool-cap-seconds", type=float, default=300.0)
        sp.add_argument("--max-completion-tokens", type=int, default=4096)
        # The robustness guards (guards.py), all frozen in the manifest; ADDENDUM_05 defaults
        sp.add_argument("--context-window", type=int, default=65536)
        sp.add_argument("--repeat-hint-at", default="off", help="a count >= 2, or off")
        sp.add_argument("--repeat-stop-at", type=int, default=5)
        sp.add_argument(
            "--repeat-requires-unchanged-tree", choices=("true", "false"), default="true"
        )
        sp.add_argument("--invalid-call-limit", type=int, default=6)
        # read_file paging (reading.py) and the output cap: ADDENDUM_06 defaults
        sp.add_argument("--read-page-lines", default="400", help="a line count, or off")
        sp.add_argument("--read-page-bytes", default="16000", help="a byte cap, or off")
        sp.add_argument("--max-output-bytes", type=int, default=20_000)
        sp.add_argument(
            "--search-tool", choices=("on", "off"), default="on", help="read-only search tool"
        )
        # The K arm's --write-path: repeatable, a repo-relative file or directory (write_scope.py)
        sp.add_argument("--write-path", action="append", default=None)
        # Harness-laid untracked/ignored paths the start check allows (untracked_allow.py, #261)
        sp.add_argument("--allow-untracked", action="append", default=None, metavar="PATH")
        sp.add_argument("--allow-untracked-glob", action="append", default=None, metavar="GLOB")
        sp.add_argument("--runs", type=Path, default=run_root_cleanup.INSTALLED_RUNS)
        sp.add_argument("--clean-run-root", action="store_true")
        add_cli_option(sp)
        if name == "resume":
            sp.add_argument("--parent-transcript", type=Path, required=True)
            sp.add_argument("--cut-turn", type=int, default=None)
            sp.add_argument("--plan", type=Path, default=None)
    return ap


def main(argv: list[str] | None = None) -> int:
    a = parser().parse_args(argv)
    a.search_tool = a.search_tool == "on"
    try:
        return run_episode(a, resume=a.cmd == "resume")
    except (corpus_io.InputRefused, RefusedStart, EndpointError, ValueError) as exc:
        print(f"LOCAL_WORKER_EPISODE_REFUSED {type(exc).__name__}: {exc}", file=sys.stderr)
        return getattr(exc, "exit_code", 2)


if __name__ == "__main__":
    sys.exit(main())

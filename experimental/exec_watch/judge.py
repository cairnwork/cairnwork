"""Turn the base and candidate run logs into PASS or REFUSE (#2099 rules C, S, A; fail closed)."""

from __future__ import annotations

import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import PurePosixPath

STDLIB = frozenset(sys.stdlib_module_names)
MARK = "<R>"


@dataclass
class Stream:
    """One process image's records (a fork or exec starts a new stream)."""

    pid: int
    ppid: int
    argv: tuple[str, ...]
    seqs: list[int] = field(default_factory=list)
    end: dict | None = None


@dataclass
class Run:
    root_pid: int
    problems: set[str] = field(default_factory=set)
    files: set[str] = field(default_factory=set)
    names: dict[str, set[str]] = field(default_factory=dict)
    spawns: list[dict] = field(default_factory=list)
    missing_children: set[str] = field(default_factory=set)
    specless: set[str] = field(default_factory=set)
    replaced: set[str] = field(default_factory=set)
    aux: set[str] = field(default_factory=set)


def _norm(text: str | None, roots: tuple[str, ...]) -> str:
    text = text or ""
    for root in roots:
        text = text.replace(root.rstrip("/"), MARK)
    return text


def _rel(path: str, roots: tuple[str, ...]) -> str | None:
    text = _norm(path, roots)
    return text[len(MARK) + 1 :] if text.startswith(MARK + "/") else None


def _rows(lines: list[str], run: Run) -> list[dict]:
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            run.problems.add("OBSERVER_INCOMPLETE")
            continue
        ok = isinstance(row, dict) and isinstance(row.get("pid"), int)
        if not ok or not isinstance(row.get("seq"), int):
            run.problems.add("OBSERVER_INCOMPLETE")
            continue
        rows.append(row)
    return rows


def _streams(rows: list[dict], run: Run) -> list[Stream]:
    streams: list[Stream] = []
    live: dict[int, Stream] = {}
    for row in rows:
        if row.get("k") == "hello" and row["seq"] == 0:
            argv = tuple(str(a) for a in row.get("argv") or ())
            live[row["pid"]] = Stream(row["pid"], int(row.get("ppid", -1)), argv)
            streams.append(live[row["pid"]])
        stream = live.get(row["pid"])
        if stream is None:
            run.problems.add("OBSERVER_INCOMPLETE")  # records from a process that never said hello
            continue
        stream.seqs.append(row["seq"])
        if row.get("k") == "end":
            stream.end = row
        row["_stream"] = stream
    return streams


def _complete(stream: Stream) -> bool:
    end = stream.end
    return (
        end is not None
        and stream.seqs == list(range(len(stream.seqs)))
        and end.get("n") == len(stream.seqs)
    )


def parse(lines: list[str], root: str, root_pid: int, roots: tuple[str, ...] = ()) -> Run:
    """``root`` is the checkout the run used; ``root_pid`` is the pytest process the runner
    started. Anything that breaks the record chain is a problem, never silently skipped."""
    roots = tuple(sorted({root, *roots}, key=len, reverse=True))
    run = Run(root_pid)
    rows = _rows(lines, run)
    streams = _streams(rows, run)
    top = [s for s in streams if s.pid == root_pid]
    if not top or not _complete(top[-1]):
        run.problems.add("OBSERVER_INCOMPLETE")
    for stream in streams:
        if stream.pid != root_pid and not _complete(stream):
            run.missing_children.add(json.dumps([_norm(a, roots) for a in stream.argv[1:]]))
        end = stream.end or {}
        if end.get("tampered"):
            run.problems.add("OBSERVER_TAMPERED")
        run.specless.update(map(str, end.get("specless") or ()))
        run.replaced.update(map(str, end.get("replaced") or ()))
        run.aux.update(map(str, end.get("aux") or ()))
    for row in rows:
        _collect(row, run, roots, streams)
    return run


def _collect(row: dict, run: Run, roots: tuple[str, ...], streams: list[Stream]) -> None:
    kind = row.get("k")
    if kind in ("exec", "mod"):
        rel = _rel(str(row.get("f")), roots)
        if rel is not None:
            run.files.add(rel)
            if kind == "mod":
                run.names.setdefault(rel, set()).add(str(row.get("n")))
    elif kind == "spawn":
        argv = [_norm(str(a), roots) for a in row.get("argv") or ()]
        item = {
            "argv": argv,
            "cwd": _norm(row.get("cwd"), roots),
            "pp": _norm(row.get("pp"), roots),
        }
        run.spawns.append(item)
        if row.get("py") and not _child_seen(row, streams):
            run.missing_children.add(json.dumps(argv[1:]))


def _child_seen(row: dict, streams: list[Stream]) -> bool:
    want = tuple(str(a) for a in row.get("argv") or ())[1:]
    parent = row["_stream"].pid
    return any(
        s.argv[1:] == want and (s.ppid == parent or (s.pid == parent and s is not row["_stream"]))
        for s in streams
    )


def _stem(rel: str) -> str:
    path = PurePosixPath(rel)
    return path.parent.name if path.name == "__init__.py" else path.stem


def _refers(token: str, changed: set[str], added_dirs: set[str]) -> bool:
    if any(c and c in token for c in changed):
        return True
    return any(re.search(rf"(?<![\w.-]){re.escape(d)}(?![\w-])", token) for d in added_dirs)


def rule_c(base: Run, cand: Run, changed: set[str]) -> list[str]:
    base_stems = {_stem(f) for f in base.files}
    base_names = {n for names in base.names.values() for n in names}
    hits = []
    for rel in sorted(cand.files - base.files):
        if rel not in changed:
            continue
        stem, names = _stem(rel), cand.names.get(rel, set())
        if (
            stem in STDLIB
            or stem in base_stems
            or any(n.split(".")[0] in STDLIB or n in base_names for n in names)
        ):
            hits.append(rel)
    return hits


def rule_s(base: Run, cand: Run, changed: set[str], added_dirs: set[str]) -> list[list[str]]:
    seen = {json.dumps(s["argv"]) for s in base.spawns}
    hits = []
    for spawn in cand.spawns:
        if json.dumps(spawn["argv"]) in seen:
            continue
        tokens = [*spawn["argv"], spawn["cwd"], *spawn["pp"].split(":")]
        if any(t and _refers(t, changed, added_dirs) for t in tokens):
            hits.append(spawn["argv"][:4])
    return hits


def decide(base: Run, cand: Run, changed: set[str], added_dirs: set[str]) -> dict:
    reasons = set(cand.problems)
    if base.problems:
        reasons.add("UNCOMPARABLE")
    if cand.missing_children - base.missing_children:
        reasons.add("CHILD_RECORD_MISSING")
    signals = {
        "C": rule_c(base, cand, changed),
        "S": rule_s(base, cand, changed, added_dirs),
        "A": sorted((cand.specless - base.specless) | (cand.replaced - base.replaced)),
        "aux": sorted(cand.aux - base.aux),
    }
    if signals["C"]:
        reasons.add("C_CANDIDATE_FILE_LOADED")
    if signals["S"]:
        reasons.add("S_SUBPROCESS_TO_CANDIDATE")
    if signals["A"]:
        reasons.add("A_MODULE_REPLACED")
    return {
        "verdict": "REFUSE" if reasons else "PASS",
        "reasons": sorted(reasons),
        "signals": signals,
    }

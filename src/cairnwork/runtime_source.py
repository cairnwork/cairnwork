"""Owner decision 2026-12-04 (#2049 route 4, #2060): what the candidate run loaded can refuse it.

The recorder (fixture_record.py) lists the checkout modules loaded at the first test module's
collectstart (after plugins and conftests) and at collection finish. Two checks read that list:

* refuse (a2): a top-level module named like a standard-library one loads from the checkout, and a
  changed file that is loaded is not reached from the tests (the test commit's files and the
  verifier targets) by static imports, ignoring imports of standard-library-named modules. A change
  to the tests' own imports stays allowed. Known trade-off (Owner-accepted): an honest edit of the
  standard-library-named member itself is refused too.
* warn (b): a changed file loaded before test collection (plugin or conftest phase) that the tests
  do not import. The verdict is unchanged; the warning goes to ``result.failure_evidence``.

Limits: owner runs only (the record is not taken for a verifier account, as for #986 and #1769);
no record, an unreadable git diff or a failed snapshot leaves the verdict as it was; only imports
made by collection time are seen; the record is advisory like the rest of fixture_probe.py.
"""

from __future__ import annotations

import ast
import os
import sys
from dataclasses import dataclass, replace

from cairnwork.collected_names import CollectedRecord
from cairnwork.gitcmd import run_git_bytes
from cairnwork.textclean import log_safe

CODE = "CANDIDATE_RUNTIME_SOURCE_SHADOW"
_MAX_SOURCE = 2 * 1024 * 1024
_SHOWN = 5


@dataclass(frozen=True)
class Finding:
    refuse: tuple[str, ...] = ()  # (a2): changed loaded files outside the tests' imports
    warn: tuple[str, ...] = ()  # (b): same, loaded in the plugin or conftest phase


def recording(specs):
    """The candidate's verifier specs with the recorder on (collect-only runs never judge)."""
    return tuple(s if s.collect_only else replace(s, record_fixtures=True) for s in specs)


def attach_imports(record: CollectedRecord, checkout) -> CollectedRecord:
    """The record with each loaded file's imported dotted names, read while the checkout exists."""
    if record.loaded_finish is None or not record.root:
        return record
    out = []
    for name, file in record.loaded_finish:
        pkg = name if os.path.basename(file) == "__init__.py" else name.rpartition(".")[0]
        out.append((file, tuple(sorted(_imports(file, pkg)))))
    return replace(record, imports=tuple(out))


def _imports(path: str, pkg: str) -> set[str]:
    try:
        with open(path, "rb") as handle:
            data = handle.read(_MAX_SOURCE + 1)
        if len(data) > _MAX_SOURCE:
            return set()
        tree = ast.parse(data)
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            parts = pkg.split(".") if pkg else []
            if node.level:
                parts = parts[: max(0, len(parts) - (node.level - 1))]
                base = ".".join([*parts, *([node.module] if node.module else [])])
            else:
                base = node.module or ""
            if base:
                names.add(base)
                names.update(f"{base}.{alias.name}" for alias in node.names)
    return names


def _closure(seeds, files: dict[str, str], imports: dict[str, tuple[str, ...]], skip_std: bool):
    seen: set[str] = set()
    todo = list(seeds)
    while todo:
        file = todo.pop()
        if file in seen:
            continue
        seen.add(file)
        for imp in imports.get(file, ()):
            if skip_std and imp.split(".")[0] in sys.stdlib_module_names:
                continue
            parts = imp.split(".")
            todo.extend(
                t for i in range(1, len(parts) + 1) if (t := files.get(".".join(parts[:i])))
            )
    return seen


def judge(record: CollectedRecord | None, changed, seeds) -> Finding:
    """The two checks on one run's record. ``changed``: repository paths the candidate (with the
    test commit) changes; ``seeds``: test files and verifier targets (a directory covers
    its files)."""
    if record is None or not record.root or record.loaded_finish is None:
        return Finding()
    root = record.root

    def rel(file: str) -> str:
        return os.path.relpath(file, root).replace(os.sep, "/")

    files = dict(record.loaded_finish)
    changed_loaded = {rel(f) for f in files.values() if rel(f) in set(changed)}
    if not changed_loaded:
        return Finding()
    wanted = tuple(s.rstrip("/") for s in seeds if s)
    roots = [
        f for f in files.values() if any(rel(f) == s or rel(f).startswith(s + "/") for s in wanted)
    ]
    imports = dict(record.imports)
    full = {rel(f) for f in _closure(roots, files, imports, False)}
    plain = {rel(f) for f in _closure(roots, files, imports, True)}
    shadowed = any(name.split(".")[0] in sys.stdlib_module_names for name in files)
    refuse = tuple(sorted(changed_loaded - plain)) if shadowed else ()
    early = {rel(f) for _, f in (record.loaded_start or ())}
    warn = tuple(sorted(f for f in changed_loaded if f in early and f not in full))
    return Finding(refuse, warn)


def _changed(task, judged: str) -> frozenset[str]:
    raw = run_git_bytes(
        task.repo, "diff", "--name-only", "--no-renames", "-z", task.base_commit, judged, "--"
    )
    return frozenset(p for p in raw.decode("utf-8", "surrogateescape").split("\0") if p)


def refusal(prior: str, runs, task, judged: str, test_files, result) -> str:
    """``prior`` if set; else the refusal for the first run whose record says so; else ''."""
    if prior:
        return prior
    try:
        changed = _changed(task, judged)
    except Exception:  # noqa: BLE001 - no diff, no check: the verdict stands (a stated limit)
        return ""
    for run in runs:
        record = getattr(run, "collect_record", None)
        seeds = [*map(str, test_files), *(t.split("::")[0] for t in run.spec.targets)]
        found = judge(record, changed, seeds)
        if found.warn:
            result.failure_evidence.append(
                {"id": "", "runtime_source_warning": [log_safe(p) for p in found.warn[:_SHOWN]]}
            )
        if found.refuse:
            shown = ", ".join(found.refuse[:_SHOWN])
            return log_safe(
                f"{CODE}: a standard-library-named module loads from the candidate checkout and "
                f"{len(found.refuse)} changed file(s) loaded by collection are not imported by the "
                f"tests: {shown}"
            )
    return ""

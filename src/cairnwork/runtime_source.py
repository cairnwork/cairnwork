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

Limits: owner runs only (the record is not taken for a verifier account, as for #986 and #1769).
The plain run alone supplies the verdict; a second, recorded run can only refuse a passing one.
A missing, incomplete or void record refuses; so does an unreadable git diff
(RUNTIME_RECORD_UNAVAILABLE).
Only imports made by collection time are seen. A loaded source over 2 MiB is UNREADABLE and
refused if changed and unreached while a standard-library-named module is loaded. Honest edits to
conftest fixtures, -p plugins or pytest_plugins modules may also be refused in that case.

Residuals tracked in #2049: non-constant and indirect loaders (including import_module and
runpy.run_path), dead static references (such as ``if False: import helper``) and same-process
record tampering can hide a changed helper. These families are not closed by this check.
"""

from __future__ import annotations

import ast
import os
import stat
import sys
from dataclasses import dataclass, replace

from cairnwork.collected_names import CollectedRecord
from cairnwork.gitcmd import run_git_bytes
from cairnwork.node_file import file_part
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
        out.append((file, tuple(sorted(_imports(file, pkg, record.root)))))
    return replace(record, imports=tuple(out))


UNREADABLE = "!"  # marker: a loaded checkout file that is not a regular file inside the root


def _read_source(path: str, root: str) -> bytes | None:
    """The bytes of a regular file under ``root``, read the way collected_names reads records:
    no FIFO blocking (O_NONBLOCK), no symlink (O_NOFOLLOW), and a size cap. None otherwise."""
    real, base = os.path.abspath(path), os.path.abspath(root)
    if os.path.commonpath([real, base]) != base:
        return None
    try:
        fd = os.open(real, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except OSError:
        return None
    with os.fdopen(fd, "rb") as handle:
        if not stat.S_ISREG(os.fstat(handle.fileno()).st_mode):
            return None
        data = handle.read(_MAX_SOURCE + 1)
    return data if len(data) <= _MAX_SOURCE else None


def _imports(path: str, pkg: str, root: str) -> set[str]:
    data = _read_source(path, root)
    if data is None:
        return {UNREADABLE}  # fail closed: judge treats the file as changed and unreached
    try:
        tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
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
    dyn, reads = _dynamic(tree)
    names.update(f"~{name}" for name in dyn)  # loaded by a constant import_module/__import__
    names.update(f"@{os.path.normpath(path)}" for path in reads)  # read or run by open/exec/compile
    return names


_DYNAMIC = frozenset({"import_module", "__import__"})
_READS = frozenset({"open", "exec", "compile"})


def _callee(func: ast.expr, aliases: dict[str, str]) -> str:
    if isinstance(func, ast.Name):
        return aliases.get(func.id, func.id)
    return func.attr if isinstance(func, ast.Attribute) else ""


def _aliases(tree: ast.AST) -> dict[str, str]:
    """Local names bound to a loader: ``from importlib import import_module as f``, ``g = open``."""
    out: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == "importlib":
            for alias in node.names:
                if alias.name == "import_module":
                    out[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
            origin = value.id if isinstance(value, ast.Name) else getattr(value, "attr", "")
            if isinstance(target, ast.Name) and origin in _DYNAMIC | _READS:
                out[target.id] = origin
    return out


def _dynamic(tree: ast.AST) -> tuple[set[str], set[str]]:
    """Names a constant ``import_module``/``__import__`` loads, and the ``.py`` paths a constant
    argument of ``open``/``exec``/``compile`` names: what the code loads or runs at run time."""
    aliases = _aliases(tree)
    names: set[str] = set()
    reads: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        callee = _callee(node.func, aliases)
        first = node.args[0] if node.args else None
        if callee in _DYNAMIC and isinstance(first, ast.Constant) and isinstance(first.value, str):
            if not first.value.startswith("."):
                names.add(first.value)
        elif callee in _READS:
            reads.update(
                a.value
                for a in node.args
                if isinstance(a, ast.Constant)
                and isinstance(a.value, str)
                and a.value.endswith(".py")
            )
    return names, reads


def _modules(root: str, changed) -> dict[str, str]:
    """Every dotted suffix of each changed .py file, so a dynamic name still finds its file after
    the module has left sys.modules."""
    out: dict[str, str] = {}
    for rel_path in changed:
        if not rel_path.endswith(".py"):
            continue
        parts = rel_path[:-3].split("/")
        if parts[-1] == "__init__":
            parts = parts[:-1]
        for i in range(len(parts)):
            out.setdefault(".".join(parts[i:]), os.path.normpath(os.path.join(root, rel_path)))
    return out


def _targets(imp: str, mods: dict[str, str], root: str) -> list[str]:
    if imp.startswith("@"):
        return [os.path.normpath(os.path.join(root, imp[1:]))]
    parts = imp.lstrip("~").split(".")
    keys = (".".join(parts[:i]) for i in range(1, len(parts) + 1))
    return [mods[k] for k in keys if k in mods]


def _closure(seeds, root: str, mods: dict[str, str], imports, skip_std: bool):
    seen: set[str] = set()
    todo = list(seeds)
    while todo:
        file = todo.pop()
        if file in seen:
            continue
        seen.add(file)
        for imp in imports.get(file, ()):
            name = imp.lstrip("~")
            std = name.split(".")[0] in sys.stdlib_module_names
            if skip_std and not imp.startswith("@") and std:
                continue
            todo.extend(_targets(imp, mods, root))
    return seen


def _case_insensitive(root: str) -> bool:
    """Whether the checkout's filesystem ignores case: the root and its case-swapped spelling are
    one inode. Any error other than "no such file" counts as insensitive (refuse, not allow)."""
    try:
        a = os.lstat(root)
        b = os.lstat(root.swapcase())
    except FileNotFoundError:
        return False
    except OSError:
        return True
    return (a.st_dev, a.st_ino) == (b.st_dev, b.st_ino)


def judge(record: CollectedRecord | None, changed, seeds) -> Finding:
    """The two checks on one run's record. ``changed``: repository paths the candidate (with the
    test commit) changes; ``seeds``: test files and verifier targets (a directory covers
    its files)."""
    if record is None or not record.root or record.loaded_finish is None:
        return Finding()
    root = record.root
    changed_set = set(changed)
    changed_index: dict[str, list[str]] = {}
    for path in changed_set if _case_insensitive(root) else ():
        changed_index.setdefault(path.casefold(), []).append(path)

    def rel(file: str) -> str:
        path = os.path.relpath(file, root).replace(os.sep, "/")
        if path in changed_set:
            return path
        for candidate in changed_index.get(path.casefold(), ()):
            if candidate != path:
                try:
                    if os.path.samefile(os.path.join(root, path), os.path.join(root, candidate)):
                        return candidate
                except OSError:  # a vanished file cannot be told apart: match by name, refuse
                    return candidate
        return path

    files = dict(record.loaded_finish)
    mods = {**_modules(root, changed), **files}
    imports = dict(record.imports)
    dynamic = [i for imps in imports.values() for i in imps if i[0] in "@~"]
    unreadable = {rel(f) for f, imps in record.imports if UNREADABLE in imps}
    refs = {t for i in dynamic for t in _targets(i, mods, root)}
    loaded = [*files.values(), *refs]
    changed_loaded = {f for f in {rel(x) for x in loaded} | unreadable if f in changed_set}
    if not changed_loaded:
        return Finding()
    wanted = tuple(s.rstrip("/") for s in seeds if s)
    roots = [
        f for f in files.values() if any(rel(f) == s or rel(f).startswith(s + "/") for s in wanted)
    ]
    full = {rel(f) for f in _closure(roots, root, mods, imports, False)}
    plain = {rel(f) for f in _closure(roots, root, mods, imports, True)}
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
    for run in runs:
        record = getattr(run, "collect_record", None)
        if (
            record is None
            or not run.observation.passed
            or not record.root
            or record.loaded_start is None
            or record.loaded_finish is None
            or {file for _, file in record.loaded_finish} != {file for file, _ in record.imports}
            or "disagrees with the recorded session status" in run.why
        ):
            return log_safe(
                "RUNTIME_RECORD_UNAVAILABLE: candidate runtime source record is incomplete"
            )
    try:
        changed = _changed(task, judged)
    except Exception:  # noqa: BLE001 - a diff failure cannot establish the candidate source
        return log_safe(
            "RUNTIME_RECORD_UNAVAILABLE: git diff failed, the changed files are unknown"
        )
    for run in runs:
        record = run.collect_record
        seeds = [*map(str, test_files), *(file_part(t) for t in run.spec.targets)]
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


def recorded_refusal(run, ctx, judged, specs, task, test_files, result, observations) -> str:
    """Only passing owner observations ask the recorder for an additional refusal."""
    if not specs or ctx.account is not None or not all(item.passed for item in observations):
        return ""
    try:
        recorded = run(
            ctx,
            judged,
            recording(specs),
            f"{result.attempt_id}-r",
            label_candidate=True,
            discard_private=True,
        )
    except Exception:  # noqa: BLE001 - a recorder failure cannot turn a passing run into success
        return log_safe("RUNTIME_RECORD_UNAVAILABLE: candidate runtime source recorder failed")
    if len(recorded) != len(specs):
        return log_safe("RUNTIME_RECORD_UNAVAILABLE: candidate runtime source run is incomplete")
    return refusal("", recorded, task, judged, test_files, result)

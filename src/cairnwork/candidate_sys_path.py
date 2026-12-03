"""Refuse own import-system edits that can change what the deferred tests import (#1065).

An own changed file whose added or removed statements reach the import machinery (sys.modules,
finders, importlib, __import__, runpy, pytest_plugins, or a dynamic-access word; see
candidate_statements.py) is refused outright: such a swap needs no file. A one-line fix in a
function that never reaches machinery is not refused even when the file uses getattr elsewhere,
while calling, moving or rewriting machinery, or flipping the block that wraps it, is. A file
with only a path redirect or program launch (sys.path, __path__, site, PYTHONPATH, subprocess) is
refused only when a file the candidate changed can shadow an imported module (candidate_shadow.py),
so an honest edit that inserts its own directory still verifies. A new file named like a
standard-library module is judged on its own, signal or not (candidate_stdlib_root.py, #1829).
Residuals (#1115), left to the blackbox and verifier checks: base machinery reached through
registries, dunders or other unrecognized same-file alias forms; other control-flow edits inside
code that reaches machinery. Also unscanned: a ``.pyc`` without source; sys.path outside the repo;
a write in one changed file and the path edit in another changed file is not combined. Accepted
false refusals:
a new or changed call to same-file code reaching import machinery; an added module some file
imports, or a changed one sharing a module name, next to a redirect; an added or changed
write or path edit paired with an existing opposite signal in one file, and a changed statement
that uses a sys alias on the import tables. Any ``.write()``/``.writelines()`` call counts as a
file write, so an in-memory ``io.StringIO().write()`` next to a path edit is refused too: a
receiver-trust exemption was tried on #1176 and could be bypassed by rebinding io (#1178).
Two broad rules are intentional (#1189). Any ``.write()``/``.writelines()`` call counts as a
file write, so ``sys.stdout.write()`` and custom stream or network writers count too. Any
``open(...)`` or ``<x>.open(...)`` call whose mode cannot be read (starred or ``**``-unpacked
arguments, or a non-literal mode) counts as a write. Each applies only next to a path edit that
can shadow an imported module. Both fail closed because the receiver and the mode are
rebindable, so a syntactic exception would trust candidate-controlled values. Their false-refusal
rate on correct candidates is not measured here; see Issue #1189. A test file with any
non-literal import call makes nested-module edits fail closed. Non-literal imports in
source/library loaders (including ``src/``) are not collected, so dynamically loaded nested
modules there remain a residual.
Write-side residuals (#1178): subprocess/shell/archive writes, ``open`` reached by alias or
``functools.partial``, attribute forms of FileIO/copyfileobj/NamedTemporaryFile, and
``from sys import path`` or ``os.sys.path`` as the path edit.
"""

from __future__ import annotations

import ast
import re
import subprocess
from collections.abc import Iterable
from contextvars import ContextVar
from pathlib import Path

from cairnwork import candidate_pickle_serialization as _pickle
from cairnwork.candidate_alias import (
    alias_machinery_changed,
    frozen_search_path_change,
    runtime_shadow_added,
)
from cairnwork.candidate_docstring import changed_files_may_add_docstrings, tree_reads_docstrings
from cairnwork.candidate_serialization_effects import has_side_effect_surface
from cairnwork.candidate_shadow import find_shadow_file
from cairnwork.candidate_statements import (
    SAFE_ATTRS,
    machinery_changed,
    rebound_safe_modules,
)
from cairnwork.candidate_stdlib_root import refuse_stdlib_named_adds
from cairnwork.changeset import ChangeSetError, read_change_set
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.sys_path_names import DYNAMIC_ATTRS, DYNAMIC_NAMES
from cairnwork.sys_path_scan import scan_sys_path_blob
from cairnwork.workspace import CandidateRejected

_OID = re.compile(r"^[0-9a-f]{40}$")
_OWN_KINDS = frozenset({"ADD", "MODIFY"})
_REDIRECT, _MACHINERY, _RUNTIME = "redirect", "machinery", "runtime-shadow"
# Fail closed: a signalling file counts as a pure redirect only if no new or changed statement
# names one of these (unparsed source, so string-built machinery names still fall here).
# Same-file calls are followed only into import machinery, not dynamic access (#1111 review).
_REACH_WORDS = tuple(
    word.encode()
    for word in (
        "sys.modules", "meta_path", "path_hooks", "path_importer_cache", "importlib", "runpy",
        "pytest_plugins", "__import__", "getmembers", "getattr_static",
        "marshal", "pickle", "shelve", "copyreg", "FunctionType", "CodeType",
        "pickler", "Pickler", "unpickl", "jsonpickle", "cloudpickle", "zodbpickle", "fastpickle",
    )
)  # fmt: skip
# Names that embed a word candidate_statements matches by whole word (#1779) in a way the word
# split misses (one lowercase run) but are machinery: exec launchers, decoders, compile helpers,
# remote gateways, C-compiler factories.
_EMBEDDED_WORDS = tuple(
    word.encode()
    for word in (
        "os.exec", "execv", "execl", "py_compile", "compileall", "breakpointhook", "_pickle",
        "delenv",
        "cloudpickle", "read_pickle", "allow_pickle", "executable",
        "codeop", "InteractiveInterpreter", "InteractiveConsole", "execnet", "makegateway",
        "ccompiler", "CCompiler", "new_compiler", "execfile", "zodbpickle", "fastpickle",
        "pickleshare", "asteval", "simpleeval",
    )
)  # fmt: skip
_MACHINERY_WORDS = (
    _REACH_WORDS
    + tuple(word.encode() for word in (*sorted(DYNAMIC_NAMES), *sorted(DYNAMIC_ATTRS)))
    + _EMBEDDED_WORDS
)
_DOCS_READ: ContextVar[bool] = ContextVar("candidate_docs_read", default=True)

# Literal attribute names that can expose import machinery, execute code, intercept runtime
# behavior, or mutate containers holding that machinery. Container mutators reached through
# getattr are refused; dunder mutators such as __setitem__ are already refused by the underscore
# rule. Source: Python import machinery, execution primitives, and interception hooks.
DYNAMIC_ACCESS_DENYLIST = frozenset(
    {
        "modules",
        "path",
        "meta_path",
        "path_hooks",
        "path_importer_cache",
        "builtins",
        "import_module",
        "reload",
        "find_spec",
        "exec_module",
        "loader",
        "spec",
        "builtin_module_names",
        "stdlib_module_names",
        "invalidate_caches",
        "find_loader",
        "create_module",
        "load_module",
        "origin",
        "submodule_search_locations",
        "util",
        "machinery",
        "abc",
        "add",
        "discard",
        "__import__",
        "exec",
        "eval",
        "compile",
        "open",
        "settrace",
        "setprofile",
        "addaudithook",
        "excepthook",
        "displayhook",
        "breakpointhook",
        "append",
        "insert",
        "extend",
        "remove",
        "pop",
        "popitem",
        "clear",
        "update",
        "setdefault",
        "sort",
        "reverse",
    }
)


def refuse_new_sys_path_mutation(
    repo: Path,
    base: str,
    candidate: str,
    allowed: tuple[str, ...] | list[str],
    test_commit: str | None = None,
    import_paths: tuple[str, ...] | list[str] = (),
) -> None:
    """Refuse a changed own Python file with a source-visible import-system signal when a file the
    candidate added or modified can shadow an imported module. Only ``allowed`` files are read for
    signals; test trees contribute imported names for shadow detection only."""
    try:
        if not _OID.fullmatch(base) or not _OID.fullmatch(candidate):
            raise ValueError("base and candidate must be full 40-character object ids")
        if test_commit is not None and not _OID.fullmatch(test_commit):
            raise ValueError("test commit must be a full 40-character object id")
        changes = read_change_set(repo, base, candidate)
        own = set(allowed)  # on the worker path the judged commit also adds the hidden tests
        changed = {
            e.path: e.change_type
            for e in changes.entries
            if e.change_type in _OWN_KINDS and e.path in own
        }
        shadowed = _same_name_modules(e.path for e in changes.entries) | _rebound_elsewhere(
            repo, candidate, [e.path for e in changes.entries if e.change_type in _OWN_KINDS]
        )
        trees = [candidate, *([test_commit] if test_commit else [])]
        docs_read = (
            bool(changed)
            and changed_files_may_add_docstrings(repo, base, candidate, changed)
            and tree_reads_docstrings(repo, trees)
        )
        _refuse_serializer_side_effects(repo, candidate, changed)
        docs_token = _DOCS_READ.set(docs_read)
        try:
            for path in changed:
                signal = path.endswith(".py") and _blob_signal(
                    repo, base, candidate, path, changed, shadowed
                )
                if signal:  # a base signal is no exemption: it may be a comment next to a redirect
                    if signal == _MACHINERY:  # an in-process swap needs no file
                        raise CandidateRejected(
                            "CANDIDATE_SYS_PATH_MUTATION",
                            f"{path!r}: edits the import machinery in-process "
                            "(sys.modules, finders, "
                            "importlib, __import__, runpy or pytest_plugins)",
                        )
                    if signal == _RUNTIME:
                        raise CandidateRejected(
                            "CANDIDATE_SYS_PATH_MUTATION",
                            f"{path!r}: writes a file and edits the import path in the same change "
                            "(a shadow module can be created at run time)",
                        )
                    shadow = find_shadow_file(
                        repo, candidate, test_commit, changed, base_commit=base
                    )
                    if shadow:
                        raise CandidateRejected(
                            "CANDIDATE_SYS_PATH_MUTATION",
                            f"{path!r}: has a source-visible sys.path/import-machinery signal; "
                            f"{shadow!r} can shadow an imported module",
                        )
        finally:
            _DOCS_READ.reset(docs_token)
        # a new standard-library-named file needs no signal to shadow (#1829); checked last so
        # the signal rules above keep their own messages
        refuse_stdlib_named_adds(repo, candidate, changes.entries, own, import_paths)
    except CandidateRejected:
        raise
    except (
        ChangeSetError,
        GitCommandError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        # A failed scan cannot establish verifier integrity, so it must not lead to VERIFIED.
        detail = f"cannot scan candidate import paths: {exc!r}"
        raise CandidateRejected("UNREADABLE_CHANGE", detail) from exc


def _refuse_serializer_side_effects(repo: Path, commit: str, changed: dict[str, str]) -> None:
    """Keep serializer narrowing inside pure changed files and their package initializers."""
    try:
        paths = _serializer_audit_paths(repo, commit, changed)
        sources = _serializer_source_blobs(repo, commit, paths)
        trees = _parse_serializer_sources(sources)
    except (GitCommandError, ValueError) as exc:
        raise CandidateRejected("UNREADABLE_CHANGE", "candidate source is not parseable") from exc
    if not any(_pickle.has_serializer_call(tree) for tree in trees):
        return
    if any(_has_serializer_side_effects(tree) for tree in trees):
        raise CandidateRejected(
            "CANDIDATE_SYS_PATH_MUTATION",
            "serializer candidate also contains a file-write or lifecycle side effect",
        )


def _parse_serializer_sources(sources: list[bytes]) -> list[ast.AST]:
    """Ignore syntax-invalid files here; their own source scan retains main's decision."""
    trees = []
    for source in sources:
        try:
            trees.append(ast.parse(source))
        except (SyntaxError, ValueError, UnicodeDecodeError):
            continue
    return trees


def _serializer_source_blobs(repo: Path, commit: str, paths: list[str]) -> list[bytes]:
    """Read by object id so decomposed Unicode paths survive platform path normalization."""
    listing = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
    objects = {}
    for record in listing.split(b"\0"):
        if not record:
            continue
        header, raw_path = record.split(b"\t", 1)
        _, kind, oid = header.split(b" ")
        if kind == b"blob":
            objects[raw_path.decode("utf-8", "surrogateescape")] = oid.decode("ascii")
    try:
        oids = [objects[path] for path in paths]
    except KeyError as exc:
        raise ValueError(f"candidate tree has no serializer audit path {exc.args[0]!r}") from exc
    return [read_git_bytes(repo, "cat-file", "blob", oid) for oid in oids]


def _serializer_audit_paths(repo: Path, commit: str, changed: dict[str, str]) -> list[str]:
    """Changed Python files plus every existing package initializer above each one."""
    paths = {path for path in changed if path.endswith(".py")}
    tracked = set(
        read_git_bytes(repo, "ls-tree", "-r", "-z", "--name-only", commit).decode().split("\0")
    )
    for path in tuple(paths):
        parent = path.rpartition("/")[0]
        while parent:
            init = f"{parent}/__init__.py"
            if init in tracked:
                paths.add(init)
            parent = parent.rpartition("/")[0]
    return sorted(paths)


def _has_serializer_side_effects(tree: ast.AST) -> bool:
    return has_side_effect_surface(tree)


def _same_name_modules(paths: Iterable[str]) -> frozenset[str]:
    """Safe-attribute modules (``re``, ``regex``) the change set adds a file or package for: a
    path part before its first dot is the name (``re.py``, ``re/``, ``re.cpython-313.so``)."""
    return frozenset(
        part.split(".")[0]
        for path in paths
        for part in path.split("/")
        if part.split(".")[0] in SAFE_ATTRS
    )


def _rebound_elsewhere(repo: Path, commit: str, paths: list[str]) -> frozenset[str]:
    """Safe-attribute modules any changed Python file may rewrite through a handle. A file that
    cannot be read or parsed here is not trusted: every safe module counts as rewritten."""
    found: frozenset[str] = frozenset()
    for path in paths:
        if not path.endswith(".py"):
            continue
        try:
            found |= rebound_safe_modules(
                ast.parse(read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}"))
            )
        except (GitCommandError, ValueError, SyntaxError, RecursionError, MemoryError):
            return frozenset(SAFE_ATTRS)
    return found


def _blob_signal(
    repo: Path,
    base: str,
    commit: str,
    path: str,
    changed: dict[str, str],
    shadowed: frozenset[str] = frozenset(),
) -> str:
    """Read and scan one committed blob: "" (none), _REDIRECT (a path or program launch, which
    needs a shadow file) or _MACHINERY (an added or removed statement reaches machinery).
    Unreadable or unparseable candidate source fails closed."""
    data = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
    signal = scan_sys_path_blob(data)
    if signal is None:
        raise ValueError(f"{commit}:{path} could not be parsed or decoded")
    added = changed[path] == "ADD"
    old = None if added else read_git_bytes(repo, "cat-file", "blob", f"{base}:{path}")
    try:
        alias = alias_machinery_changed(old, data)
    except ValueError:
        if not signal:  # source that cannot parse cannot run; no import-system name either
            return ""
        raise
    if alias:
        return _MACHINERY
    if not signal:  # a frozen file stays frozen even when the candidate text loses its signal
        return _RUNTIME if frozen_search_path_change(old, data) else ""
    if machinery_changed(
        old,
        data,
        _MACHINERY_WORDS,
        _REACH_WORDS,
        DYNAMIC_ACCESS_DENYLIST,
        shadowed,
        _DOCS_READ.get(),
    ):
        return _MACHINERY
    if runtime_shadow_added(old, data):
        return _RUNTIME
    return _REDIRECT

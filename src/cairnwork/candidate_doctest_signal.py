"""Refuse a stdlib-named member when pytest may run doctests that import or run candidate code.

A new file named like a standard-library module (``json.py``) can replace the real module when a
doctest imports it or edits the import path while pytest runs (#2044). This module decides whether
the commit tree may start such a doctest and wires the answer into the path gate
(``candidate_sys_path.py``). The earlier version (#2048) listed the ways a ``pytest_*`` hook name
can be bound and was bypassed by the next form each round. The rules now do not list forms:

1. Text doctests are judged by content (candidate_doctest_text.py): every non-Python file with
   ``>>>`` is read, its examples are parsed (never run), and an import-path write or reflection
   counts. A bare import in an example also refuses an added file of the same name. Every symlink
   is read as the file it resolves to, under its own name; one that does not resolve in the tree
   fails closed.
2. Config switches: an ``addopts`` word that holds ``doctest`` (``-p no:doctest`` aside), starts
   with ``@`` (an argument file), a ``pytest11`` entry point (raw text, and the decoded
   entry-point groups of pyproject.toml), a ``doctest_encoding`` that is not utf-8 or ascii, a
   config line break other than ``\\n`` (the two ini parsers may split it differently), a committed
   bytecode or extension module (Python may run it instead of the source read here), or a
   symlinked pytest input.
3. Start-up code is judged, not refused (candidate_doctest_closure.py): every ``conftest.py``,
   ``-p`` / ``pytest_plugins`` / ``import_plugin`` plugin, in-tree module named by a config value or
   ``addopts`` word (every key: a plugin may import any key's value; for ``filterwarnings`` only
   the category field), the in-tree modules they import and their ancestor ``__init__.py`` form
   the closure, judged by K1, K3, G1-G5 and the import-path scanner. Two invariants carry it and
   list no cases: (1) a ``getoption`` value is never bound - it is read only in a test, comparison
   with literals, f-string or ``str``/``bool``/``int``/``repr``/``len``, every other use fails
   closed (candidate_doctest_options.py); (2) every dotted-name lookup follows each path component
   through symlinks as the kernel does and fails closed on a gitlink or a link that does not
   resolve, and a config word that names an in-tree stem but does not resolve as a dotted import
   path fails closed. A ``-p`` / ``pytest_plugins`` name with no in-tree file (an installed plugin)
   fails closed.
4. Every Python file of the tree is judged by T1-T4 (candidate_doctest_names.py): dunders,
   ``pytest_`` names (allowed in a closure file only in the K1 positions), ``doctest`` and
   ``_pytest`` / ``pluggy`` names; a closure file reached through a link is judged under its real
   path as well.

Fail closed: git, parse, decode, over-cap or any other error while deciding counts as enabled.
Capability ceiling: library state changed by a plain method call in a module imported at
collection, installed plugins loaded without ``-p`` (the verifier turns autoload off; a test that
starts pytest with another environment is the launcher gate's case), ``PYTEST_ADDOPTS``, code
written to disk at run time, ``doctest_namespace`` objects; entry points in setup.py / setup.cfg
built at run time (they act only once the candidate is installed, and installing runs the
candidate's build code, which no source rule can bound). The cost is a refusal of a stdlib-named
add or change in a repository whose start-up code breaks a closure rule (see the closure, names,
hooks and options modules for the false refusals of each rule), uses an installed ``-p`` plugin,
or has a config word that looks like an in-tree module but does not resolve.
"""

from __future__ import annotations

import ast
import codecs
import configparser
import importlib.machinery
import re
import shlex
import tomllib
from collections.abc import Iterable, Mapping

from cairnwork.candidate_doctest_closure import closure
from cairnwork.candidate_doctest_names import tree_unsafe
from cairnwork.candidate_doctest_text import (
    link_files,
    read_blobs,
    regular_blobs,
    text_doctests,
    tree_entries,
)
from cairnwork.candidate_stdlib_imports import (
    _CONFIGS,
    _has_doctest_addopts,
    _ini_pytest_options,
    _toml_pytest_options,
)
from cairnwork.candidate_stdlib_root import _import_dir, _is_new, _name_is_imported, _tree_paths
from cairnwork.gitcmd import GitCommandError
from cairnwork.workspace import CandidateRejected

_ENTRY_POINT_FILES = {"pyproject.toml", "setup.cfg", "setup.py"}
_FAILURES = (
    GitCommandError,
    OSError,
    ValueError,  # includes UnicodeError
    SyntaxError,
    MemoryError,
    RecursionError,
    LookupError,
    TypeError,
    AttributeError,
    configparser.Error,
    tomllib.TOMLDecodeError,
)
_SCAN_FAIL: tuple[bool, dict[str, set[str]]] = (True, {})
_PLAIN_HEADER = re.compile(r"\[[^\[\]#;]*\]")
# Files Python can import or run in place of a ``.py`` source (bytecode, extension modules).
_COMPILED = (".pyc", ".pyo", ".pyd", ".so", *importlib.machinery.EXTENSION_SUFFIXES)
# Line breaks other than ``\n`` that ``str.splitlines`` honours and configparser does not.
_OTHER_BREAKS = "".join(map(chr, (0x0D, 0x0B, 0x0C, 0x1C, 0x1D, 0x1E, 0x85, 0x2028, 0x2029)))


def refuse_doctest_launched_members(repo, candidate: str, entries: Iterable, own: set[str]) -> None:
    """Raise CANDIDATE_SYS_PATH_MUTATION for an own added or modified file named like a
    standard-library module when pytest may run a doctest that imports it, or when a doctest
    example imports its name (added files only). ``entries`` are the change-set entries."""
    entries = list(entries)
    named = [
        (e.path, e.change_type)
        for e in entries
        if e.path in own and _is_new(e) and _import_dir(e.path) is not None
    ]
    if not named:
        return
    tree: dict[str, str] = {}
    try:
        tree = _tree_paths(repo, candidate)
        enabled, imported = doctest_scan(repo, candidate, tree)
    except _FAILURES:
        enabled, imported = _SCAN_FAIL
    for path, change in named:
        if enabled or (change == "ADD" and _name_is_imported(path, imported, tree)):
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                f"{path!r}: adds a file named like a standard-library module where it can be an "
                "import root, so it could replace the real module at run time",
            )


def doctest_enabled(repo, commit: str, tree: dict[str, str]) -> bool:
    """True when the tree may run doctests this gate cannot prove harmless. Fails closed."""
    return doctest_scan(repo, commit, tree)[0]


def doctest_scan(repo, commit: str, tree: dict[str, str]) -> tuple[bool, dict[str, set[str]]]:
    """``(enabled, text_imports)``: the verdict and the import keys of each text doctest file.
    Fails closed to ``(True, {})``."""
    try:
        return _scan(repo, commit, tree)
    except _FAILURES:
        return _SCAN_FAIL


def _leaf(path: str) -> str:
    return path.rsplit("/", 1)[-1].casefold()


def _is_pytest_input(path: str) -> bool:
    leaf = _leaf(path)
    return (
        leaf in _CONFIGS
        or leaf in _ENTRY_POINT_FILES
        or leaf in ("conftest.py", "entry_points.txt")
    )


def _scan(repo, commit: str, tree: dict[str, str]) -> tuple[bool, dict[str, set[str]]]:
    entries = tree_entries(repo, commit)
    links = {path: oid for path, (mode, oid) in entries.items() if mode == "120000"}
    if any(_is_pytest_input(path) for path in links):
        return _SCAN_FAIL  # the gate reads link text, not the target
    regular = regular_blobs(entries)
    blobs = read_blobs(repo, [*regular.values(), *links.values()])
    targets = {path: blobs[oid].decode("utf-8", "surrogateescape") for path, oid in links.items()}
    files = {path: blobs[oid] for path, oid in regular.items()}
    files.update(link_files(repo, entries))  # a link is read as its target, under its own name
    py = {path: raw for path, raw in files.items() if path.casefold().endswith(".py")}
    other = {path: raw for path, raw in files.items() if path not in py}
    launched, plugins, texts = _config_scan(files)
    if launched:
        return _SCAN_FAIL
    text_signal, imported = text_doctests(other)
    if text_signal:
        return _SCAN_FAIL
    trees = closure(files, entries, targets, plugins, texts)  # ValueError: fail closed
    if any(tree_unsafe(parsed, True) for parsed in trees.values()):
        return _SCAN_FAIL
    for path, raw in sorted(py.items()):
        if path not in trees and tree_unsafe(ast.parse(raw, filename=path), False):
            return _SCAN_FAIL
    return False, imported


def _config_scan(files: Mapping[str, bytes]) -> tuple[bool, set[str], list[str]]:
    """``(launched, plugins, texts)``: whether pytest config, entry-point or metadata files, or
    committed bytecode or extension modules may switch doctests on (module docstring 2); the ``-p``
    plugins; and every config text whose in-tree module names join the closure (docstring 3)."""
    plugins: set[str] = set()
    texts: list[str] = []
    launched = (True, plugins, texts)
    for path in sorted(files):
        leaf, raw = _leaf(path), files[path]
        if leaf.endswith(_COMPILED):
            return launched  # e.g. an unchecked-hash __pycache__/conftest.*.pyc
        if (
            leaf == "entry_points.txt" or leaf in _ENTRY_POINT_FILES
        ) and b"pytest11" in raw.lower():
            return launched  # egg-info / dist-info metadata that python -m pytest loads
        if leaf == "pyproject.toml" and _toml_entry_points(raw):
            return launched
        if leaf not in _CONFIGS:
            continue
        text = raw.decode("utf-8").replace("\r\n", "\n")
        if any(char in text for char in _OTHER_BREAKS):
            return launched  # iniconfig and configparser may split these lines differently
        if not leaf.endswith(".toml") and _odd_header(text):
            return launched
        parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
        for table in parse(text):
            addopts = table.get("addopts", "")
            words = _addopts_words(addopts)
            if _has_doctest_addopts(addopts) or _mentions_doctest(words) or _odd_encoding(table):
                return launched
            if any(word.startswith("@") for word in words):
                return launched  # an argument file can hold any option
            plugins |= _addopts_plugins(words)
            texts += _config_texts(table)
    return False, plugins, texts


def _config_texts(table: Mapping) -> list[str]:
    """Every string of a pytest config table (nested tables and lists walked); a ``filterwarnings``
    entry gives only its category field, the third ``:`` field (module docstring 3)."""
    found: list[str] = []
    pending: list[tuple[str, object]] = list(table.items())
    while pending:
        key, value = pending.pop()
        if isinstance(value, dict):
            pending.extend(value.items())
        elif isinstance(value, (list, tuple)):
            pending.extend((key, item) for item in value)
        elif key == "filterwarnings":
            found += [(line.split(":") + ["", "", ""])[2] for line in str(value).split("\n")]
        else:
            found.append(str(value))
    return found


def _odd_header(text: str) -> bool:
    """An ini line that starts with ``[`` but is not one plain ``[name]``: pytest's iniconfig drops
    an inline ``#`` / ``;`` comment from it while configparser keeps it in the section name, so the
    two readers may see different sections (``[pytest] # see [1]``)."""
    return any(
        line.lstrip().startswith("[") and not _PLAIN_HEADER.fullmatch(line.strip())
        for line in text.split("\n")
    )


def _toml_entry_points(raw: bytes) -> bool:
    """A decoded entry-point group of pyproject.toml that names pytest (TOML escapes undone)."""
    data = tomllib.loads(raw.decode("utf-8"))
    project, tool = data.get("project", {}), data.get("tool", {})
    groups = [project.get("entry-points", {})]
    groups.append(tool.get("poetry", {}).get("plugins", {}) if isinstance(tool, dict) else {})
    return any("pytest" in str(name).casefold() for group in groups for name in group)


def _addopts_words(addopts: object) -> list[str]:
    return [str(w) for w in addopts] if isinstance(addopts, list) else shlex.split(str(addopts))


def _squash(text: str) -> str:
    """Case-folded ``text`` without ``-`` and ``_``: how argparse spellings of one name compare."""
    return text.casefold().replace("-", "").replace("_", "")


def _mentions_doctest(words: list[str]) -> bool:
    """Any addopts word that holds ``doctest`` once case and ``-``/``_`` are ignored (an option
    can be switched on by any spelling argparse accepts). Only the plugin-disable spellings
    ``-p no:doctest`` and ``-pno:doctest`` are allowed."""
    for index, word in enumerate(words):
        if "doctest" not in _squash(word):
            continue
        previous = words[index - 1] if index else ""
        if word in ("no:doctest", "-pno:doctest") and (word != "no:doctest" or previous == "-p"):
            continue
        return True
    return False


def _addopts_plugins(words: list[str]) -> set[str]:
    """Modules loaded by ``-p`` in addopts; ``no:`` switches are skipped."""
    names = set()
    for index, word in enumerate(words):
        name = ""
        if word == "-p" and index + 1 < len(words):
            name = words[index + 1]
        elif word.startswith("-p") and not word.startswith("-p="):
            name = word[2:]
        if name and not name.startswith("no:"):
            names.add(name)
    return names


def _odd_encoding(table: dict) -> bool:
    """A doctest_encoding that is not utf-8 or ascii (an unknown codec counts as odd)."""
    value = table.get("doctest_encoding")
    if value is None:
        return False
    try:
        name = codecs.lookup(str(value).strip()).name
    except LookupError:
        return True
    return name not in ("utf-8", "ascii")

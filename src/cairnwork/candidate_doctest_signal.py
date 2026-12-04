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
   with ``@`` (an argument file), a ``-p`` plugin whose file is not in the tree or breaks the
   closure rules, a ``pytest11`` entry point (raw text, and the decoded entry-point groups of
   pyproject.toml), a ``doctest_encoding`` that is not utf-8 or ascii, a config line break other
   than ``\\n`` (the two ini parsers may split it differently), a committed bytecode or extension
   module (Python may run it instead of the source read here), or a symlinked pytest input.
3. The closure is every ``conftest.py``, every literal ``pytest_plugins`` / ``import_plugin`` /
   ``-p`` plugin, every in-tree module named by a dotted word of ANY pytest config value or
   addopts word (#2094: pytest imports a ``filterwarnings`` / ``-W`` category ``mod.W`` while it
   parses its config, and a plugin may import another key's value; the gate cannot know which key
   a pytest version or plugin reads that way, so it does not list keys; cost: a config word that
   happens to name a module puts that module under the closure rules), every in-tree module they
   import (absolute names matched by path suffix, relative
   names resolved from the file, ``from a import b`` also as ``a.b``) and every ancestor
   ``__init__.py`` of those files, followed to a fixed point. Its files are judged by the identifier
   rules K1 and K3, the hook allowlist (candidate_doctest_names.py, candidate_doctest_hooks.py) and
   the import-path scanner ``writes_import_path`` (subprocess, pickle, importlib and the like).
4. Every Python file of the tree is judged by T1-T4 (same module): dunders, ``pytest_`` names
   outside the closure, ``doctest`` and ``_pytest`` / ``pluggy`` names.

Fail closed: git, parse, decode, over-cap or any other error while deciding counts as enabled.
Capability ceiling (see the other modules): library state changed by a plain method call, installed
plugins, ``PYTEST_ADDOPTS``, code written to disk at run time, ``doctest_namespace`` objects;
entry points in setup.py / setup.cfg built at run time (they act only once the candidate is
installed, and installing runs the candidate's build code, which no source rule can bound); a
plugin file matched by path suffix may be a decoy (more refusals). The cost is a refusal of a
stdlib-named add in a repository with such code.
"""

from __future__ import annotations

import ast
import codecs
import configparser
import importlib.machinery
import posixpath
import re
import shlex
import tomllib
from collections.abc import Iterable, Mapping

from cairnwork.candidate_doctest_hooks import squash
from cairnwork.candidate_doctest_names import closure_unsafe, loaded_plugins, tree_unsafe
from cairnwork.candidate_doctest_text import (
    link_files,
    read_blobs,
    regular_blobs,
    text_doctests,
    tree_entries,
)
from cairnwork.candidate_path_write import writes_import_path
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
_DOTTED = re.compile(r"[^\W\d]\w*(?:\.[^\W\d]\w*)*")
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
    links = {path for path, (mode, _oid) in entries.items() if mode == "120000"}
    if any(_is_pytest_input(path) for path in links):
        return _SCAN_FAIL  # the gate reads link text, not the target
    regular = regular_blobs(entries)
    blobs = read_blobs(repo, regular.values())
    files = {path: blobs[oid] for path, oid in regular.items()}
    files.update(link_files(repo, entries))  # a link is read as its target, under its own name
    py = {path: raw for path, raw in files.items() if path.casefold().endswith(".py")}
    other = {path: raw for path, raw in files.items() if path not in py}
    launched, plugins, named = _config_scan(files)
    if launched:
        return _SCAN_FAIL
    text_signal, imported = text_doctests(other)
    if text_signal:
        return _SCAN_FAIL
    trees, closure = _closure(py, tree, links, plugins, named)
    if closure is None:
        return _SCAN_FAIL
    for path, raw in sorted(py.items()):
        parsed = trees.get(path) or ast.parse(raw, filename=path)
        if tree_unsafe(parsed, path in closure):
            return _SCAN_FAIL
    return False, imported


def _config_scan(files: Mapping[str, bytes]) -> tuple[bool, set[str], set[str]]:
    """``(launched, plugins, named)`` from pytest config, entry-point and metadata files, and
    committed bytecode or extension modules (Python may run them instead of the source this gate
    reads). ``named`` holds every dotted word of every pytest config value (module docstring 3)."""
    plugins: set[str] = set()
    named: set[str] = set()
    launched = (True, plugins, named)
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
            named |= _dotted_words([*words, table])
    return False, plugins, named


def _dotted_words(values: list) -> set[str]:
    """Every dotted identifier in the strings of ``values`` (lists and tables walked)."""
    found: set[str] = set()
    while values:
        value = values.pop()
        if isinstance(value, (list, tuple)):
            values.extend(value)
        elif isinstance(value, dict):
            values.extend(value.values())
        else:
            found.update(_DOTTED.findall(str(value)))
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


def _mentions_doctest(words: list[str]) -> bool:
    """Any addopts word that holds ``doctest`` once case and ``-``/``_`` are ignored (a computed
    conftest option can be switched on by any spelling argparse accepts). Only the plugin-disable
    spellings ``-p no:doctest`` and ``-pno:doctest`` are allowed."""
    for index, word in enumerate(words):
        if "doctest" not in squash(word):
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


def _suffix_index(tree: Mapping[str, str]) -> dict[str, list[str]]:
    """Every path suffix that starts at a directory boundary, with the paths that end in it."""
    index: dict[str, list[str]] = {}
    for path in sorted(tree):
        parts = path.split("/")
        for start in range(len(parts)):
            index.setdefault("/".join(parts[start:]), []).append(path)
    return index


def _module_files(index: Mapping[str, list[str]], name: str, prefixes: bool = False) -> list[str]:
    """In-tree files a dotted module name may be: ``a/b.py`` and ``a/b/__init__.py`` by path
    suffix, also for every dotted prefix of ``name`` when ``prefixes`` is set."""
    parts = name.split(".")
    found: list[str] = []
    for end in range(1, len(parts) + 1) if prefixes else [len(parts)]:
        stem = "/".join(parts[:end])
        found += index.get(f"{stem}.py", []) + index.get(f"{stem}/__init__.py", [])
    return found


def _imported_files(
    parsed: ast.Module, path: str, index: Mapping[str, list[str]], tree
) -> list[str]:
    """In-tree modules a closure file imports, by the suffix rule or from its own directory."""
    found: list[str] = []
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found += _module_files(index, alias.name, prefixes=True)
        elif isinstance(node, ast.ImportFrom) and node.level:
            base = path.rpartition("/")[0]
            for _ in range(node.level - 1):
                base = base.rpartition("/")[0]
            root = posixpath.join(base, *(node.module or "").split(".")) if node.module else base
            for stem in [root, *(posixpath.join(root, a.name) for a in node.names)]:
                found += [
                    p for p in (f"{stem}.py", posixpath.join(stem, "__init__.py")) if p in tree
                ]
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found += _module_files(index, module, prefixes=True)
            for alias in node.names:
                found += _module_files(index, f"{module}.{alias.name}", prefixes=False)
    return found


def _package_markers(path: str, tree: Mapping[str, str]) -> list[str]:
    """The ``__init__.py`` of every ancestor directory of ``path``, the root included."""
    dirs = path.split("/")[:-1]
    markers = (posixpath.join(*dirs[:end], "__init__.py") for end in range(len(dirs) + 1))
    return [marker for marker in markers if marker in tree]


def _closure(
    py: Mapping[str, bytes],
    tree: Mapping[str, str],
    links: set[str],
    plugins: set[str],
    named: set[str],
) -> tuple[dict[str, ast.Module], set[str] | None]:
    """The parsed closure files and their paths, or ``(…, None)`` when one breaks a rule, cannot be
    read or is a symlink, or a plugin it names has no file in the tree (installed plugin). A
    config word in ``named`` that is no in-tree module adds nothing (builtin or installed name)."""
    index = _suffix_index(tree)
    pending = [path for path in sorted(py) if _leaf(path) == "conftest.py"]
    for name in sorted(named):
        pending.extend(_module_files(index, name, prefixes=True))
    for name in sorted(plugins):
        files = _module_files(index, name)
        if not files:
            return {}, None
        pending.extend(files)
    trees: dict[str, ast.Module] = {}
    while pending:
        path = pending.pop()
        if path in trees:
            continue
        if path in links or path not in py:
            return trees, None
        parsed = trees[path] = ast.parse(py[path], filename=path)
        loaded = loaded_plugins(parsed)
        if closure_unsafe(parsed) or loaded is None or writes_import_path(py[path]):
            return trees, None
        for name in loaded:
            files = _module_files(index, name)
            if not files:
                return trees, None  # installed or computed plugin: its source cannot be seen
            pending.extend(files)
        pending.extend(_imported_files(parsed, path, index, tree))
        pending.extend(_package_markers(path, tree))
    return trees, set(trees)

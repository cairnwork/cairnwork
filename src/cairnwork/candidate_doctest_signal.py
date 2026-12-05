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
3. Start-up code counts as a launch (fail closed): pytest imports it before it collects, and it can
   switch doctests on. That is any ``conftest.py`` (a link included), any ``-p`` plugin, and any
   pytest config value or ``addopts`` word that names an in-tree module: a component of the text
   (split on ``.``, ``:``, ``=``, ``,``, ``/``, quotes, brackets and blanks) equals, case and
   Unicode form aside, the stem of an in-tree ``.py`` file, the directory of an ``__init__.py``, or
   the name of a symlink or gitlink (an import goes through a link under the link's own name, so a
   link to a directory counts). Every key is read (a plugin may import any key's value); for
   ``filterwarnings`` only the category field, the one part pytest imports. A stem that itself
   holds a separator is matched as a substring. Judging such code instead of refusing it is left
   to the closure / option follow-up of #2044.
4. Every Python file of the tree is judged by T1-T4 (candidate_doctest_names.py): dunders,
   ``pytest_`` names, ``doctest`` and ``_pytest`` / ``pluggy`` names.

Fail closed: git, parse, decode, over-cap or any other error while deciding counts as enabled.
Capability ceiling: library state changed by a plain method call in a module imported at
collection, installed plugins loaded without ``-p`` (the verifier turns autoload off; a test that
starts pytest with another environment is the launcher gate's case), ``PYTEST_ADDOPTS``, code
written to disk at run time, ``doctest_namespace`` objects; entry points in setup.py / setup.cfg
built at run time (they act only once the candidate is installed, and installing runs the
candidate's build code, which no source rule can bound). The cost is a refusal of a stdlib-named
add or change in a repository with a conftest, a ``-p`` plugin or a config word that names an
in-tree module.
"""

from __future__ import annotations

import ast
import codecs
import configparser
import importlib.machinery
import re
import shlex
import tomllib
import unicodedata
from collections.abc import Iterable, Mapping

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
from cairnwork.changeset import read_change_set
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
_COMMENTED_HEADER = re.compile(r"(?m)^[ \t]*\[([^\[\]#;]*)\][ \t]*[#;].*$")
_PLAIN_HEADER = re.compile(r"\[[^\[\]#;]*\]")
_SEPARATORS = re.compile(r"[\s.:=,/\\'\"\[\]()]+")
_NAMED_LINKS = frozenset({"120000", "160000"})  # symlinks and gitlinks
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
        enabled, imported = doctest_scan(
            repo, candidate, tree, frozenset(path for path, _change in named)
        )
    except _FAILURES:
        enabled, imported = _SCAN_FAIL
    for path, change in named:
        if enabled or (change == "ADD" and _name_is_imported(path, imported, tree)):
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                f"{path!r}: adds a file named like a standard-library module where it can be an "
                "import root, so it could replace the real module at run time",
            )


def doctest_lock_armed(repo, base: str | None, candidate: str) -> bool:
    """True when the candidate adds or changes a file named like a standard-library module: the
    case ``refuse_doctest_launched_members`` judges statically, so the run also carries the
    runtime doctest lock (doctest_lock_hook.py, #2113). A superset of that gate's scope (it does
    not know ``own``); any error while deciding arms the lock."""
    if base is None:
        return True  # no base to diff against: fail closed
    try:
        entries = read_change_set(repo, base, candidate).entries
        return any(_is_new(e) and _import_dir(e.path) is not None for e in entries)
    except Exception:  # noqa: BLE001  # fail closed: an unreadable change set arms the lock
        return True


def doctest_enabled(repo, commit: str, tree: dict[str, str]) -> bool:
    """True when the tree may run doctests this gate cannot prove harmless. Fails closed."""
    return doctest_scan(repo, commit, tree)[0]


def doctest_scan(
    repo, commit: str, tree: dict[str, str], exempt: frozenset[str] = frozenset()
) -> tuple[bool, dict[str, set[str]]]:
    """``(enabled, text_imports)``: the verdict and the import keys of each text doctest file.
    ``exempt`` are added stdlib-named compiled members: they do not count as committed bytecode
    (a bare import of the name is refused separately). Fails closed to ``(True, {})``."""
    try:
        return _scan(repo, commit, tree, exempt)
    except _FAILURES:
        return _SCAN_FAIL


def _fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def _leaf(path: str) -> str:
    return path.rsplit("/", 1)[-1].casefold()


def _is_pytest_input(path: str) -> bool:
    leaf = _leaf(path)
    return (
        leaf in _CONFIGS
        or leaf in _ENTRY_POINT_FILES
        or leaf in ("conftest.py", "entry_points.txt")
    )


def _scan(
    repo, commit: str, tree: dict[str, str], exempt: frozenset[str] = frozenset()
) -> tuple[bool, dict[str, set[str]]]:
    entries = tree_entries(repo, commit)
    if any(_leaf(path) == "conftest.py" for path in entries):
        return _SCAN_FAIL  # start-up code (module docstring 3)
    links = {path for path, (mode, _oid) in entries.items() if mode == "120000"}
    if any(_is_pytest_input(path) for path in links):
        return _SCAN_FAIL  # the gate reads link text, not the target
    regular = regular_blobs(entries)
    blobs = read_blobs(repo, regular.values())
    files = {path: blobs[oid] for path, oid in regular.items()}
    broken: set[str] = set()
    dir_links: dict[str, str] = {}
    files.update(link_files(repo, entries, broken, dir_links))
    # a link is read as its target, under its own name
    broken |= {link for link, target in dir_links.items() if _empty_tree(entries, files, target)}
    py = {path: raw for path, raw in files.items() if path.casefold().endswith(".py")}
    other = {path: raw for path, raw in files.items() if path not in py}
    if _config_scan(files, _module_stems(entries, broken), exempt):
        return _SCAN_FAIL
    text_signal, imported = text_doctests(other)
    if text_signal:
        return _SCAN_FAIL
    for path, raw in sorted(py.items()):
        if tree_unsafe(ast.parse(raw, filename=path)):
            return _SCAN_FAIL
    return False, imported


def _config_scan(
    files: Mapping[str, bytes], stems: set[str], exempt: frozenset[str] = frozenset()
) -> bool:
    """True when pytest config, entry-point or metadata files, or committed bytecode or extension
    modules may switch doctests on or load start-up code (module docstring 2 and 3)."""
    for path in sorted(files):
        leaf, raw = _leaf(path), files[path]
        if leaf.endswith(_COMPILED) and path not in exempt:
            return True  # e.g. an unchecked-hash __pycache__/conftest.*.pyc
        if (
            leaf == "entry_points.txt" or leaf in _ENTRY_POINT_FILES
        ) and b"pytest11" in raw.lower():
            return True  # egg-info / dist-info metadata that python -m pytest loads
        if leaf == "pyproject.toml" and _toml_entry_points(raw):
            return True
        if leaf not in _CONFIGS:
            continue
        text = raw.decode("utf-8").replace("\r\n", "\n")
        if any(char in text for char in _OTHER_BREAKS):
            return True  # iniconfig and configparser may split these lines differently
        if not leaf.endswith(".toml") and _odd_header(text):
            text = _COMMENTED_HEADER.sub(lambda m: f"[{m.group(1)}]", text)
            if _odd_header(text):
                return True  # a header the two readers may still split differently
        parse = _toml_pytest_options if leaf.endswith(".toml") else _ini_pytest_options
        for table in parse(text):
            addopts = table.get("addopts", "")
            words = _addopts_words(addopts)
            if _has_doctest_addopts(addopts) or _mentions_doctest(words) or _odd_encoding(table):
                return True
            if any(word.startswith("@") for word in words):
                return True  # an argument file can hold any option
            if _addopts_plugins(words):
                return True  # a -p plugin runs at start-up
            if any(_names_module(value, stems) for value in _config_texts(table)):
                return True
    return False


def _empty_tree(
    entries: Mapping[str, tuple[str, str]], files: Mapping[str, bytes], top: str
) -> bool:
    """True when the directory ``top`` holds nothing but blank regular ``.py`` files: a link to it
    imports no code."""
    prefix = f"{top}/" if top else ""
    inside = [path for path in entries if path.startswith(prefix)]
    return all(
        path.casefold().endswith(".py")
        and entries[path][0] in ("100644", "100755")
        and not files.get(path, b"x").strip()
        for path in inside
    )


def _module_stems(
    entries: Mapping[str, tuple[str, str]], broken: set[str] = frozenset()
) -> set[str]:
    """Folded names an import may reach in the tree (module docstring 3)."""
    stems: set[str] = set()
    for path, (mode, _oid) in entries.items():
        parts = path.split("/")
        leaf = parts[-1]
        if leaf.casefold().endswith(".py"):
            stem = leaf[:-3]
            if stem.casefold() == "__init__":
                stem = parts[-2] if len(parts) > 1 else ""
            stems.add(_fold(stem))
        elif mode in _NAMED_LINKS and path not in broken:  # a loop or dangling link imports nothing
            stems.add(_fold(leaf))
    stems.discard("")
    return stems


def _names_module(text: str, stems: set[str]) -> bool:
    folded = _fold(text)
    if not stems.isdisjoint(_SEPARATORS.split(folded)):
        return True
    return any(_SEPARATORS.search(stem) and stem in folded for stem in stems)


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


_DOCTEST_OPTIONS = tuple(
    _squash(name)
    for name in (
        "--doctest-modules",
        "--doctest-report",
        "--doctest-glob",
        "--doctest-ignore-import-errors",
        "--doctest-continue-on-failure",
    )
)


def _mentions_doctest(words: list[str]) -> bool:
    """Any addopts word that holds ``doctest`` once case and ``-``/``_`` are ignored (an option
    can be switched on by any spelling argparse accepts). Only the plugin-disable spellings
    ``-p no:doctest`` and ``-pno:doctest`` are allowed, and a ``--`` word whose name part is no
    prefix (abbreviation) of a doctest option, such as ``--doctest-modules-xyz``: argparse rejects
    it, so it switches nothing on."""
    for index, word in enumerate(words):
        if "doctest" not in _squash(word):
            continue
        previous = words[index - 1] if index else ""
        if word in ("no:doctest", "-pno:doctest") and (word != "no:doctest" or previous == "-p"):
            continue
        if word.startswith("--") and not any(
            name.startswith(_squash(word.split("=", 1)[0])) for name in _DOCTEST_OPTIONS
        ):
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

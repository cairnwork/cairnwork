"""The start-up closure of the doctest launch gate: which files pytest may import before it collects
(#2044, closure / option follow-up of #2094).

pytest imports some code before it collects tests, and that code can switch doctests on. The closure
is every ``conftest.py``, every ``-p`` / literal ``pytest_plugins`` / ``import_plugin`` plugin,
every in-tree module named by a pytest config value or ``addopts`` word, every in-tree module those
files import, and the ancestor ``__init__.py`` of each, to a fixed point. Each file is judged by
candidate_doctest_names.py (K1, K3, constants, hook allowlist G1-G5, invariant 1) and the
import-path scanner. Two invariants carry the walk; neither lists cases:

Invariant 1 (candidate_doctest_options.py): a ``getoption`` / ``getvalue`` / ``getvalueorskip``
value is never treated as bound. It may only be read where it cannot be kept or handed on; every
other use fails closed. pytest's live ``override_ini`` list therefore cannot be reached, whatever
the alias, receiver, keyword or helper (the O family of round 1/2).

Invariant 2 (this module): every dotted name -> tree file lookup goes through the link resolver.
A dotted name is tried under every directory of the tree (pytest and plugins add roots), and the
path ``root/a/b.py`` / ``root/a/b/__init__.py`` is followed one component at a time through
symlinks exactly as the kernel does (``resolve_path`` of candidate_doctest_text.py); a component
that is a gitlink, or a link that is absolute, leaves the tree or loops, raises ``ValueError``
(fail closed). The file found is judged under its real path, whatever its suffix (a ``.py`` link
to a ``.txt`` is parsed as Python). So a directory link (``evillink -> real``), a file link or a
chain of them cannot hide a module from the walk (the W family). A config word is split on
blanks, ``:``, ``=``, ``,``, ``/``, quotes and brackets (for ``filterwarnings`` only the category
field, the part pytest imports). A word whose component equals, case and Unicode form aside, the
stem of an in-tree file, ``__init__.py`` directory or link must be a dotted identifier path whose
longest resolving prefix covers every such component; it then joins the closure. Otherwise it
fails closed (``evil-mod.W``, ``1evil.W``, ``src.evilmod.W`` beside ``evilmod.py``). A word that
names no stem adds nothing. A ``-p`` / ``pytest_plugins`` name with no in-tree file is an installed
plugin whose source cannot be seen: fail closed. Imports a closure file makes that find no
in-tree file are taken as standard-library or installed modules.

Capability ceiling: a module reached only through a name built at run time (refused in closure
files by the reflection names of candidate_doctest_names.py), installed plugins loaded without
``-p``, ``PYTEST_ADDOPTS``, a ``sys.path`` root outside the tree. Costs: every directory is a
root, so a same-named file anywhere joins the closure and is judged (more refusals, never fewer);
a config word that merely looks like an in-tree module but does not resolve is refused; a
gitlink or an outward link on any lookup path is refused.
"""

from __future__ import annotations

import ast
import posixpath
import re
import unicodedata
from collections.abc import Mapping

from cairnwork.candidate_doctest_names import closure_unsafe, loaded_plugins
from cairnwork.candidate_doctest_text import resolve_path
from cairnwork.candidate_path_write import writes_import_path

_GITLINK = "160000"
_NAMED_LINKS = frozenset({"120000", _GITLINK})
_SEPARATORS = re.compile(r"[\s.:=,/\\'\"\[\]()]+")
_WORD_BREAKS = re.compile(r"[\s:=,/\\'\"\[\]()]+")
Found = list[tuple[str, str]]  # (path as Python looks it up, real path after links)


def fold(text: str) -> str:
    return unicodedata.normalize("NFC", text).casefold()


def module_stems(entries: Mapping[str, tuple[str, str]]) -> set[str]:
    """Folded names an import may reach in the tree: ``.py`` stems, ``__init__.py`` directories,
    and the names of symlinks and gitlinks (an import goes through a link under its own name)."""
    stems: set[str] = set()
    for path, (mode, _oid) in entries.items():
        parts = path.split("/")
        leaf = parts[-1]
        if leaf.casefold().endswith(".py"):
            stem = leaf[:-3]
            if stem.casefold() == "__init__":
                stem = parts[-2] if len(parts) > 1 else ""
            stems.add(fold(stem))
        elif mode in _NAMED_LINKS:
            stems.add(fold(leaf))
    stems.discard("")
    return stems


class Lookup:
    """Dotted name -> in-tree files, every path component followed through links (invariant 2)."""

    def __init__(self, entries: Mapping[str, tuple[str, str]], targets, files) -> None:
        self._targets: Mapping[str, str] = targets
        self._files: Mapping[str, bytes] = files
        self._gitlinks = {path for path, (mode, _oid) in entries.items() if mode == _GITLINK}
        dirs = {
            "/".join(parts[:end])
            for parts in (path.split("/") for path in entries)
            for end in range(1, len(parts))
        }
        self.roots = sorted(dirs | {""})
        self._names = dirs | set(entries)

    def real(self, path: str) -> str:
        whole = resolve_path(path, self._targets)
        parts = whole.split("/")
        if any("/".join(parts[:end]) in self._gitlinks for end in range(1, len(parts) + 1)):
            raise ValueError(f"{path!r}: lookup reaches into a gitlink")
        return whole

    def at(self, stem: str) -> Found:
        """``stem.py`` and ``stem/__init__.py`` whose real file is in the tree."""
        found: Found = []
        if not stem:
            return found
        for lookup in (f"{stem}.py", posixpath.join(stem, "__init__.py")):
            real = self.real(lookup)
            if real in self._files:
                found.append((lookup, real))
        return found

    def module(self, name: str, prefixes: bool = False) -> Found:
        """Files ``name`` (and each dotted prefix when ``prefixes``) may be under any root."""
        parts = name.split(".")
        if any(not part or "/" in part or part in (".", "..") for part in parts):
            return []
        found: Found = []
        for root in self.roots:
            head = posixpath.join(root, parts[0])
            if head not in self._names and f"{head}.py" not in self._names:
                continue  # nothing, not even a link, starts this name under ``root``
            for end in range(1, len(parts) + 1) if prefixes else [len(parts)]:
                found += self.at(posixpath.join(root, *parts[:end]))
        return found

    def markers(self, lookup: str) -> Found:
        """The ``__init__.py`` of every ancestor directory of ``lookup``, the root included."""
        dirs = lookup.split("/")[:-1]
        found: Found = []
        for end in range(len(dirs) + 1):
            marker = posixpath.join(*dirs[:end], "__init__.py")
            real = self.real(marker)
            if real in self._files:
                found.append((marker, real))
        return found


def word_modules(look: Lookup, text: str, stems: set[str]) -> Found:
    """In-tree modules a config text names; ValueError when it names a stem that does not resolve
    as a dotted identifier path (module docstring)."""
    folded = fold(text)
    if any(_SEPARATORS.search(stem) and stem in folded for stem in stems):
        raise ValueError(f"{text!r}: names an in-tree file whose name holds a separator")
    found: Found = []
    for word in _WORD_BREAKS.split(text):
        parts = word.split(".")
        hits = [fold(part) in stems for part in parts]
        if not any(hits):
            continue
        if not all(part.isidentifier() for part in parts):
            raise ValueError(f"{word!r}: names an in-tree module but is not an import path")
        covered = 0
        for end in range(1, len(parts) + 1):
            files = look.module(".".join(parts[:end]))
            if files:
                found += files
                covered = end
        if any(hits[covered:]):
            raise ValueError(f"{word!r}: names an in-tree module that does not resolve")
    return found


def _imported(parsed: ast.Module, lookup: str, look: Lookup) -> Found:
    """In-tree modules a closure file imports; relative names from the path it was imported as."""
    found: Found = []
    for node in ast.walk(parsed):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found += look.module(alias.name, prefixes=True)
        elif isinstance(node, ast.ImportFrom) and node.level:
            base = lookup.rpartition("/")[0]
            for _ in range(node.level - 1):
                base = base.rpartition("/")[0]
            root = posixpath.join(base, *(node.module or "").split(".")) if node.module else base
            for stem in [root, *(posixpath.join(root, a.name) for a in node.names)]:
                found += look.at(stem)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            found += look.module(module, prefixes=True)
            for alias in node.names:
                found += look.module(f"{module}.{alias.name}")
    return found


def _plugins(look: Lookup, names) -> Found:
    found: Found = []
    for name in sorted(names):
        files = look.module(name)
        if not files:
            raise ValueError(f"{name!r}: plugin source is not in the tree (installed plugin)")
        found += files
    return found


def closure(
    files: Mapping[str, bytes],
    entries: Mapping[str, tuple[str, str]],
    targets: Mapping[str, str],
    plugins: set[str],
    texts: list[str],
) -> dict[str, ast.Module]:
    """``real path -> AST`` of every closure file. Raises ``ValueError`` (fail closed) when a file
    breaks a rule or a lookup cannot be decided (module docstring)."""
    look = Lookup(entries, targets, files)
    stems = module_stems(entries)
    pending: Found = []
    for path in sorted(entries):
        if path.rsplit("/", 1)[-1].casefold() == "conftest.py":
            real = look.real(path)
            if real not in files:
                raise ValueError(f"{path!r}: conftest is not a file in the tree")
            pending.append((path, real))
    pending += _plugins(look, plugins)
    for text in texts:
        pending += word_modules(look, text, stems)
    trees: dict[str, ast.Module] = {}
    seen: set[str] = set()
    while pending:
        lookup, real = pending.pop()
        if lookup in seen:
            continue
        seen.add(lookup)
        if real not in trees:
            raw = files[real]
            trees[real] = ast.parse(raw, filename=real)
            if closure_unsafe(trees[real]) or writes_import_path(raw):
                raise ValueError(f"{real!r}: start-up code breaks a closure rule")
        loaded = loaded_plugins(trees[real])
        if loaded is None:
            raise ValueError(f"{real!r}: computed plugin name")
        pending += _plugins(look, loaded)
        pending += _imported(trees[real], lookup, look)
        pending += look.markers(lookup)
    return trees

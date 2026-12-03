"""Whether a commit's own Python code may change where Python imports from (#382).

``sealed_packages`` seals a directory only when nothing in the base (or in a test commit already
in the repository) can put it in front of sys.path. The tests, conftests and the code they import
can live anywhere in the checkout: ``python -m pytest`` puts the checkout root on sys.path, a
directory without ``__init__.py`` imports as a namespace package, a conftest in one test root can
import a root-level package, and another test root's conftest runs in the same session. So every
Python file of the commit is read, not only those near a test root.

Scope: the base and the test commit are the target repository's own code, not the candidate's.
The scan is meant to catch the ways ordinary code changes sys.path or starts Python: the path
words (the tables live in ``sys_path_names``), ``sys``/``os`` and the import-system modules under
any name or by ``from`` import, in every Python file of the commit, modules handed on as values,
names built at run time, and files it cannot read. It is not meant to resist code written so that
such a change goes unseen.

A commit may change it when one of its Python files (``.py``/``.pyw``, any case)

- holds one of ``PATH_WORDS`` (a plain byte search: comments and strings count too), or
- uses the ``sys`` module under any name (``import sys as s``) for anything but a ``SAFE_SYS``
  attribute (``s.path``, ``from sys import path``, ``f(sys)``), takes a ``sys`` attribute from
  any other object (``os.sys``) or imports ``sys`` from another module (``from os import sys as
  s`` binds a sys name; a relative ``from .os import`` is never os), or names a function of
  ``os`` (also ``posix``, ``nt``) that starts a program, under any name
  (``from os import system``), or
- reaches an attribute, imports or runs code by a name built at run time: uses one of
  ``DYNAMIC_NAMES`` (``getattr(logging, "sys")``, ``exec``) or ``DYNAMIC_ATTRS``
  (``m.__dict__``, ``pkgutil.resolve_name``, ``discover``), or calls monkeypatch's string-target
  ``setattr``/``delattr``, or uses unittest's ``main``/``TestProgram`` other than in a call with a
  string module, or pytest's ``main`` at all (``sys_path_runners``), or
- imports one of ``IMPORT_MODULES`` (``site``, ``runpy``, ``importlib.util``) or a submodule,
  takes sys, os or one of them from another object (``logging.os``, ``from random import _os``,
  a ``HELD`` or, on a chain from an imported module, a ``HELD_IF_IMPORTED`` name, also in a
  class pattern, or any ``from`` import of one), uses an imported module but through its
  attributes (``m = logging``, ``f(os)``; a lowercase name a ``from`` import binds counts too,
  except when called or as a decorator), or writes ``os.environ`` (anything but a subscript
  read, ``in`` or ``.get``), or
- cannot be read: it may name one of those modules (or holds a non-ASCII byte, which an
  identifier may normalize from) and this interpreter cannot parse it (a syntax or encoding
  error), or it is a symlink; a file that names none of them reaches them only through a word,
  or
- declares a source encoding other than UTF-8, ASCII or Latin-1, which a byte search cannot read;

when the commit tracks compiled code Python may import (``.pyc``, ``.pyo``, ``.pyd``, ``.so``) or
a symlink whose target may lie outside the commit (absolute, above the root, or through another
tracked symlink), since Python may import code there the scan never reads;
or when it has more than ``MAX_FILES`` Python files or ``MAX_BYTES`` of them, or git fails. Every
one of these answers seals nothing, the stricter outcome: each directory counts as an import root,
as before #382.

A module-level bare ``import inspect`` / ``import types`` read only through ``SAFE_ATTRS`` is
exempt only when every Python file of the commit is readable and none has a star import (a star
import would hand the name to another file, #1966); the function-local exemption is unconditional.
"""

from __future__ import annotations

import ast
import codecs
import io
import re
import subprocess
import tokenize
import warnings
from pathlib import Path

from cairnwork.gitcmd import GitCommandError, run_git, run_git_bytes
from cairnwork.sys_path_benign import benign_imports, is_import_module
from cairnwork.sys_path_names import (
    DYNAMIC_ATTRS,
    DYNAMIC_NAMES,
    HELD,
    HELD_IF_IMPORTED,
    IMPORT_MODULES,
    PATH_WORDS,
    SAFE_SYS,
)
from cairnwork.sys_path_runners import RUNNERS, Runners
from cairnwork.sys_path_scope import param_reads

MAX_FILES = 20_000
MAX_BYTES = 64 << 20  # 64 MiB of Python source, read at once
_REGULAR = ("100644", "100755")
_SYMLINK = "120000"
_SOURCE = (".py", ".pyw")
_COMPILED = (".pyc", ".pyo", ".pyd", ".so")
_WORDS = tuple(word.encode() for word in PATH_WORDS)
_OS_MODULES = frozenset({"os", "posix", "nt"})
_OS_RUN = frozenset({"system", "popen", "putenv", "startfile"})
_OS_RUN_PREFIXES = ("exec", "spawn", "posix_spawn")
_ENVIRON_READS = frozenset({"get", "copy", "keys", "items", "values"})
_PLAIN_ENCODINGS = frozenset({"utf-8", "utf-8-sig", "iso8859-1", "ascii"})  # codecs names
_PARSE_NAMES = (
    {"sys", "environ"} | _OS_MODULES | DYNAMIC_NAMES | DYNAMIC_ATTRS | HELD | HELD_IF_IMPORTED
    | {part for module in IMPORT_MODULES for part in module.split(".")} | set(RUNNERS)
)  # fmt: skip
# Files worth parsing: those that may name one of the above (see the module docstring).
_MAY_NAME = re.compile(
    rb"\b_*(?:" + b"|".join(n.encode() for n in sorted(_PARSE_NAMES)) + rb")\b|[^\x00-\x7f]"
)


def may_edit_sys_path(repo: Path, commit: str) -> bool:
    """Whether commit's Python code may change sys.path or start Python another way (see the
    module docstring); True whenever the scan cannot tell."""
    found = _python_blobs(repo, commit)
    if found is None:
        return True
    oids, links = found
    blobs = _read_blobs(repo, [*oids, *links.values()])
    if blobs is None:
        return True
    if any(
        _leaves(path, target, links) for path, target in zip(links, blobs[len(oids) :], strict=True)
    ):
        return True
    module_level_ok = not _has_star_import(blobs[: len(oids)])
    return any(
        scan_sys_path_blob(data, module_level_ok=module_level_ok) is not False
        for data in blobs[: len(oids)]
    )


def tree_has_star_import(repo: Path, commit: str) -> bool:
    """Whether commit has a star import or cannot be trusted to have none."""
    found = _python_blobs(repo, commit)
    if found is None:
        return True
    oids, links = found
    blobs = _read_blobs(repo, [*oids, *links.values()])
    if blobs is None:
        return True
    if any(
        _leaves(path, target, links) for path, target in zip(links, blobs[len(oids) :], strict=True)
    ):
        return True
    return _has_star_import(blobs[: len(oids)])


def _has_star_import(blobs: list[bytes]) -> bool:
    """Treat any parse failure as a possible star import."""
    for data in blobs:
        try:
            tree = ast.parse(data)
        except (SyntaxError, ValueError, RecursionError, MemoryError):
            return True
        if any(
            isinstance(node, ast.ImportFrom) and any(alias.name == "*" for alias in node.names)
            for node in ast.walk(tree)
        ):
            return True
    return False


def _python_blobs(repo: Path, commit: str) -> tuple[list[str], dict[str, str]] | None:
    """The distinct blob ids of commit's Python files, and its other symlinks (path -> blob id);
    None when a Python file is a symlink, compiled code is tracked, there are too many or too
    large, or git fails."""
    try:
        listing = run_git(repo, "ls-tree", "-r", "-l", "-z", "--full-tree", commit)
    except (GitCommandError, OSError, ValueError, subprocess.SubprocessError):
        return None
    oids: dict[str, None] = {}
    links: dict[str, str] = {}
    total = files = 0
    for entry in filter(None, listing.split("\0")):
        meta, path = entry.split("\t", 1)
        mode, kind, oid, size = meta.split()
        if kind == "blob" and not size.isdigit():
            return None
        leaf = path.rpartition("/")[2].casefold()
        if leaf.endswith(_COMPILED) and kind == "blob":
            return None
        if mode == _SYMLINK and not leaf.endswith(_SOURCE):
            links[path] = oid
            continue
        if not leaf.endswith(_SOURCE) or kind != "blob":
            continue
        if mode not in _REGULAR:  # a symlink: what it points at may not be in the commit
            return None
        files += 1
        if oid not in oids:
            oids[oid] = None
            total += int(size)
    if files > MAX_FILES or total > MAX_BYTES:
        return None
    return list(oids), links


def _leaves(path: str, target: bytes, links: dict[str, str]) -> bool:
    """Whether the tracked symlink at path may point outside the commit: its target is absolute
    or not UTF-8, climbs above the root, or passes through another tracked symlink (whose own
    target a plain path walk cannot follow)."""
    try:
        steps = target.decode().split("/")
    except UnicodeDecodeError:
        return True
    if target.startswith(b"/"):
        return True
    parts = path.split("/")[:-1]
    for step in steps:
        if step == "..":
            if not parts:
                return True
            parts.pop()
        elif step not in {"", "."}:
            parts.append(step)
            if "/".join(parts) in links:
                return True
    return False


def _read_blobs(repo: Path, oids: list[str]) -> list[bytes] | None:
    """The contents of oids, in order, from one ``git cat-file --batch``; None on any failure."""
    if not oids:
        return []
    try:
        out = run_git_bytes(
            repo, "cat-file", "--batch", stdin="".join(f"{o}\n" for o in oids).encode()
        )
    except (GitCommandError, OSError, ValueError, subprocess.SubprocessError):
        return None
    blobs, pos = [], 0
    for oid in oids:
        end = out.find(b"\n", pos)
        header = out[pos:end].split() if end >= 0 else []
        if len(header) != 3 or header[:2] != [oid.encode(), b"blob"] or not header[2].isdigit():
            return None
        start = end + 1
        stop = start + int(header[2])
        if out[stop : stop + 1] != b"\n":
            return None
        blobs.append(out[start:stop])
        pos = stop + 1
    return blobs


def may_edit_sys_path_blob(data: bytes) -> bool:
    """Whether one source blob may change import behavior; True also means unreadable."""
    return _mentions(data)


def _mentions(data: bytes) -> bool:
    """Whether one source blob may change imports; preserve the existing scanner interface."""
    return _scan_blob(data) is not False


def scan_sys_path_blob(data: bytes, *, module_level_ok: bool = False) -> bool | None:
    """Return a signal, or None when encoding/parsing prevents a trustworthy scan."""
    return _scan_blob(data, module_level_ok=module_level_ok)


def _scan_blob(data: bytes, *, module_level_ok: bool = False) -> bool | None:
    """Scan one source blob; None distinguishes unreadable input from a detected signal."""
    if any(word in data for word in _WORDS):
        return True
    if not _plain_encoding(data):
        return None
    if not _MAY_NAME.search(data):
        return False
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # invalid escapes and the like are no answer
            tree = ast.parse(data)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return None  # callers fail closed when changed input cannot be parsed
    return _uses_import_system(tree, module_level_ok=module_level_ok)


def _plain_encoding(data: bytes) -> bool:
    """Whether data's declared source encoding spells every ASCII name in ASCII bytes, as the
    byte search above assumes (``utf-7`` spells ``sys`` as ``s+AHk-s``)."""
    try:
        name = tokenize.detect_encoding(io.BytesIO(data).readline)[0]
        return codecs.lookup(name).name in _PLAIN_ENCODINGS
    except (SyntaxError, LookupError):
        return False


def _uses_import_system(tree: ast.AST, *, module_level_ok: bool = False) -> bool:
    nodes = list(ast.walk(tree))
    sys_names, os_names, modules, roots = {"sys"}, set(_OS_MODULES), set(), set()
    from_modules = set()  # names a ``from`` import binds that are spelled like a module
    plain = benign_imports(tree, module_level_ok=True) if module_level_ok else benign_imports(tree)
    runners = Runners()
    for node in nodes:
        if id(node) not in plain and _dynamic(node):
            return True
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.add(alias.asname or alias.name.partition(".")[0])
                if alias.asname and alias.name == "sys":
                    sys_names.add(alias.asname)
                elif alias.asname and alias.name in _OS_MODULES:
                    os_names.add(alias.asname)
        elif isinstance(node, ast.ImportFrom):
            names = [alias.name for alias in node.names]
            roots.update(alias.asname or alias.name for alias in node.names)
            from_modules.update(
                alias.asname or alias.name for alias in node.names if alias.name.islower()
            )
            if _imports_held(node.module, names, node.level):  # ``from logging import sys``
                return True
            if node.level == 0 and node.module == "sys":
                if any(name not in SAFE_SYS for name in names):
                    return True
            elif node.level == 0 and node.module in _OS_MODULES:
                sys_names.update(a.asname or a.name for a in node.names if a.name == "sys")
                if any(name in {"*", "environ"} or _starts_programs(name) for name in names):
                    return True
        runners.note(node)
    if runners.run_in_process(nodes):
        return True
    roots |= modules | sys_names | os_names
    own = param_reads(tree, _PARSE_NAMES)  # a parameter is not the module (#1941)
    return _reaches(
        nodes, sys_names, os_names, modules, roots, from_modules - modules - sys_names, own
    )


def _reaches(
    nodes: list[ast.AST],
    sys_names: set[str],
    os_names: set[str],
    modules: set[str],
    roots: set[str],
    from_modules: set[str],
    own: set[int],
) -> bool:
    """Whether an attribute reaches sys, os or the import system, sys is used for anything but a
    SAFE_SYS attribute, os.environ is written, or an imported module is used but through one of
    its attributes (``m = logging``, ``f(os)``: the receiver may then take any attribute). roots
    are the names an import binds, where a HELD_IF_IMPORTED chain counts. from_modules are the
    lowercase names a ``from`` import binds (``from os import path``), which may be a module or
    a function: they may also be called or decorate. own are the loads of a function's own
    parameter (sys and os are never exempt: a bare ``sys`` is judged by its name)."""
    safe: set[int] = set()
    for node in nodes:
        if isinstance(node, ast.Call) and _named(node.func, from_modules):
            safe.add(id(node.func))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            safe.update(id(d) for d in node.decorator_list if _named(d, from_modules))
        if isinstance(node, ast.Attribute):
            if _held(node, roots) or (_named(node.value, os_names) and _starts_programs(node.attr)):
                return True
            if _named(node.value, sys_names) and node.attr in SAFE_SYS:
                safe.add(id(node.value))
            if _named(node.value, (modules | from_modules) - sys_names):
                safe.add(id(node.value))
            if node.attr in _ENVIRON_READS and _environ(node.value, os_names):
                safe.add(id(node.value))
        elif isinstance(node, ast.Subscript) and isinstance(node.ctx, ast.Load):
            if _environ(node.value, os_names):
                safe.add(id(node.value))
        elif isinstance(node, ast.Compare) and all(
            isinstance(op, (ast.In, ast.NotIn)) for op in node.ops
        ):
            safe.update(id(c) for c in node.comparators if _environ(c, os_names))
    return any(
        id(node) not in safe
        and not (id(node) in own and getattr(node, "id", "") not in sys_names | os_names)
        and (
            (
                _named(node, sys_names | modules | from_modules)
                and isinstance(getattr(node, "ctx", None), ast.Load)
            )
            or _environ(node, os_names)
        )
        for node in nodes
    )


def _held(node: ast.Attribute, roots: set[str]) -> bool:
    """Whether node takes sys, os or an IMPORT_MODULES module from another object."""
    name = node.attr.lstrip("_")
    if name in HELD:
        return True
    if name not in HELD_IF_IMPORTED:
        return False
    base = node.value
    while isinstance(base, ast.Attribute):
        base = base.value
    return _named(base, roots)


def _imports_held(module: str | None, names: list[str], level: int = 0) -> bool:
    """Whether ``from module import names`` takes sys, os or an IMPORT_MODULES module, or a
    DYNAMIC name, from another module (a relative module is never os, and its module part names
    the package's own module, so it is not compared with IMPORT_MODULES)."""
    for name in names:
        bare = name.lstrip("_")
        if bare in HELD - {"sys", "os", "posix", "nt"} or name in DYNAMIC_NAMES | DYNAMIC_ATTRS:
            return True
        if bare in HELD_IF_IMPORTED:  # a ``from`` import is a chain from an imported module
            return True
        if bare in {"sys", "os", "posix", "nt"} and (level or module not in _OS_MODULES):
            return True  # ``from logging import sys``, ``from random import _os``
        if module and not level and is_import_module(f"{module}.{name}", IMPORT_MODULES):
            return True
    return False


def _environ(node: ast.AST, os_names: set[str]) -> bool:
    return (
        isinstance(node, ast.Attribute) and node.attr == "environ" and _named(node.value, os_names)
    )


def _dynamic(node: ast.AST) -> bool:
    """Whether node reaches an attribute or runs code by a name built at run time, or imports one
    of IMPORT_MODULES."""
    if isinstance(node, ast.Name):
        return node.id in DYNAMIC_NAMES
    if isinstance(node, ast.Attribute):
        return node.attr in DYNAMIC_ATTRS
    if isinstance(node, ast.MatchClass):
        return any(
            a.lstrip("_") in HELD | HELD_IF_IMPORTED or a in DYNAMIC_ATTRS or _starts_programs(a)
            for a in node.kwd_attrs
        )
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        # monkeypatch's ``setattr("mod.attr", value)`` and ``delattr("mod.attr")`` import by name
        wanted = {"setattr": 3, "delattr": 2}.get(node.func.attr, 0)
        return len(node.args) + len([k for k in node.keywords if k.arg != "raising"]) < wanted
    if isinstance(node, ast.Import):
        return any(is_import_module(a.name, IMPORT_MODULES) for a in node.names)
    if isinstance(node, ast.ImportFrom):
        return not node.level and is_import_module(node.module or "", IMPORT_MODULES)
    return False


def _named(node: ast.AST, names: set[str]) -> bool:
    return isinstance(node, ast.Name) and node.id in names


def _starts_programs(name: str) -> bool:
    return name in _OS_RUN or name.startswith(_OS_RUN_PREFIXES)

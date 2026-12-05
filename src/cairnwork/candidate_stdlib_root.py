"""Refuse new standard-library-named files where they can become top-level imports (#1829).

The path gate (candidate_sys_path.py) looks for a shadow module only when a changed file carries a
path or import-machinery signal. A file named like a standard-library module (``json.py``, a
``json/__init__.py`` package, a compiled ``json.so``) added in a directory the base already makes a
search root has no such signal, yet it wins over the real module. This check judges the added name
and the directory alone.

A newly added name (including a compiled ``__pycache__`` form) that equals a standard-library
module or a pytest-family name is refused unless the directory is provably not a search root: it
holds an ``__init__.py`` in the candidate tree, it is not named by a ``pythonpath`` setting, and
no ``.pth`` / ``sitecustomize`` / ``usercustomize`` file or Python source with a path signal exists
in the tree (a word in a comment is no signal, #1948). An added package member is also refused when
source that can resolve it as a top-level import imports its name bare, when pytest collection can
execute unscanned source formats, or when a Python launch may put the member on the child's import
path. A standard-library-named module the change reaches or removes only through a symlink
(candidate_stdlib_alias.py, #2049): under a launcher or a loose tree any reported change refuses;
with neither, a reported standard-library-named module file or package marker refuses when its real
directory may be a root by the same test as a direct add (the root, ``src`` and ``pythonpath``
tests also on the directory as the visible path spells it); other reports (a member of a
standard-library-named package, removed code) need a launcher or a loose tree; a link that cannot
be followed refuses when its own directory may be a root, an unreadable tree always (#2093).
The repository root (depth 0) and any directory without ``__init__.py`` always count as possible
roots (a test file, a ``conftest.py`` or ``python -m`` from it makes it one). A configuration file
that cannot be read, is over the read cap, is not UTF-8 or does not parse counts as "may name any
directory". Residuals (#1829), left to a run-time module-origin check: a directory with
``__init__.py`` that the verifier command or the environment outside the repository
(``PYTHONPATH``, ``--import-mode``) makes a root; names outside the fixed list below. Accepted
false refusals: a bare directory that is never a root (documentation or example directories, a
namespace-package layout) and a directory a ``.pth`` file adds after the standard library.
"""

from __future__ import annotations

import configparser
import posixpath
import re
import tomllib
import unicodedata
from collections.abc import Iterable
from typing import Any

from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _ALWAYS_SHADOW, _read_source_blobs, _source_batches
from cairnwork.candidate_stdlib_alias import UNFOLLOWED, UNREADABLE, stdlib_alias_changes
from cairnwork.candidate_stdlib_imports import imports_and_launchers, pytest_unknown_launcher
from cairnwork.candidate_symlink_roots import with_symlink_aliases
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES
from cairnwork.stdlib_names import STDLIB_NAMES
from cairnwork.test_commit_paths import _keys
from cairnwork.workspace import CandidateRejected

# Fixed standard-library names plus the shared CPython names from 3.10–3.13 and the gate
# interpreter, so this gate never misses names known to those runtimes.
_STDLIB = frozenset(
    (
        "__future__ _abc _aix_support _android_support _apple_support _ast _ast_unparse "
        "_asyncio _bisect _blake2 _bootlocale _bz2 _codecs _codecs_cn _codecs_hk "
        "_codecs_iso2022 _codecs_jp _codecs_kr _codecs_tw _collections _collections_abc "
        "_colorize _compat_pickle _contextvars _csv _ctypes _curses _curses_panel _datetime "
        "_dbm _decimal _dummy_thread _elementtree _frozen_importlib "
        "_frozen_importlib_external _functools _gdbm _hashlib _heapq _hmac _imp "
        "_interpchannels _interpqueues _interpreters _io _ios_support _json _locale _lsprof "
        "_lzma _markupbase _md5 _multibytecodec _multiprocessing _opcode _opcode_metadata "
        "_operator _osx_support _overlapped _pickle _posixshmem _posixsubprocess _py_abc "
        "_py_warnings _pydatetime _pydecimal _pyio _pylong _pyrepl _queue _random "
        "_remote_debugging _scproxy _sha1 _sha2 _sha3 _signal _sitebuiltins _socket _sqlite3 "
        "_sre _ssl _stat _statistics _string _strptime _struct _suggestions _symtable "
        "_sysconfig _thread _threading_local _tkinter _tokenize _tracemalloc _types _typing "
        "_uuid _warnings _weakref _weakrefset _winapi _wmi _zoneinfo _zstd abc aifc "
        "annotationlib antigravity argparse array ast asynchat asyncio asyncore atexit "
        "audioop base64 bdb binascii binhex bisect builtins bz2 cProfile calendar cgi cgitb "
        "chunk cmath cmd code codecs codeop collections colorsys compileall compression "
        "concurrent configparser contextlib contextvars copy copyreg crypt csv ctypes curses "
        "dataclasses datetime dbm decimal difflib dis distutils doctest dummy_threading email "
        "encodings ensurepip enum errno faulthandler fcntl filecmp fileinput fnmatch "
        "formatter fractions ftplib functools gc genericpath getopt getpass gettext glob "
        "graphlib grp gzip hashlib heapq hmac html http idlelib imaplib imghdr imp importlib "
        "inspect io ipaddress itertools json keyword lib2to3 linecache locale logging lzma "
        "macpath mailbox mailcap marshal math mimetypes mmap modulefinder msilib msvcrt "
        "multiprocessing netrc nis nntplib nt ntpath nturl2path numbers opcode operator "
        "optparse os ossaudiodev parser pathlib pdb pickle pickletools pipes pkgutil platform "
        "plistlib poplib posix posixpath pprint profile pstats pty pwd py_compile pyclbr "
        "pydoc pydoc_data pyexpat queue quopri random re readline reprlib resource "
        "rlcompleter runpy sched secrets select selectors shelve shlex shutil signal site "
        "smtpd smtplib sndhdr socket socketserver spwd sqlite3 sre_compile sre_constants "
        "sre_parse ssl stat statistics string stringprep struct subprocess sunau symbol "
        "symtable sys sysconfig syslog tabnanny tarfile telnetlib tempfile termios test "
        "textwrap this threading time timeit tkinter token tokenize tomllib trace traceback "
        "tracemalloc tty turtle turtledemo types typing unicodedata unittest urllib uu uuid "
        "venv warnings wave weakref webbrowser winreg winsound wsgiref xdrlib xml xmlrpc "
        "zipapp zipfile zipimport zlib zoneinfo "
    ).split()
)
_STDLIB |= STDLIB_NAMES
# conftest is not a real module: adding one replaces nothing, so it is judged by the old rules
_NAMES = frozenset(n.casefold() for n in _STDLIB | (_ALWAYS_SHADOW - {"conftest"}))
_MODULE_SUFFIXES = (".py", ".pyc", ".pyo", ".so", ".pyd")
_CONFIGS = frozenset({n for n, _, _ in _CANDIDATES})
_OVERRIDE = re.compile(r"(^|\s)(-o|--override-ini)|pythonpath|python_paths", re.IGNORECASE)
_PATH_KEYS = frozenset({"pythonpath", "python_paths"})
_STARTUP = frozenset({"sitecustomize.py", "usercustomize.py"})
# a config the gate cannot read may name any directory
_CONFIG_ERRORS = (GitCommandError, UnicodeError, ValueError, configparser.Error)
_CONFIG_ERRORS += (tomllib.TOMLDecodeError, TypeError, AttributeError)


def refuse_stdlib_named_adds(
    repo,
    candidate: str,
    entries: Iterable,
    own: set[str],
    import_paths: Iterable[str] = (),
    test_commit: str | None = None,
) -> None:
    """Raise CANDIDATE_SYS_PATH_MUTATION for a new own file named like a standard-library module
    whose directory may be an import root. ``entries`` are the change-set entries; only paths in
    ``own`` (the allowed files) are judged."""
    entries = list(entries)
    named = [
        (e.path, d)
        for e in entries
        if e.path in own and _is_new(e) and (d := _import_dir(e.path)) is not None
    ]
    # deleting a package marker turns its directory into a possible root (#1869)
    unmarked = [
        e.path.rpartition("/")[0]
        for e in entries
        if e.change_type == "DELETE" and _is_marker(e.path)
    ]
    moved = stdlib_alias_changes(repo, candidate, entries, own, _NAMES)  # #2049: via a symlink
    if not named and not unmarked and not moved:
        return
    tree: dict[str, str] = {}
    imported: dict[str, set[str]] = {}
    launcher = False
    try:
        tree = _tree_paths(repo, candidate)
        roots = _pythonpath_dirs(repo, candidate, tree)  # None: may name any directory
        if roots is not None:
            roots |= frozenset(_fold(posixpath.normpath(path)) for path in import_paths if path)
        previous_roots = _previous_pythonpath_dirs(repo, entries)
        if roots is None or previous_roots is None:
            roots = None
        else:
            roots |= previous_roots
            roots = with_symlink_aliases(repo, candidate, roots, entries)  # #1996
        loose = roots is None or _startup_or_path_signal(repo, tree)
        imported, launcher = imports_and_launchers(repo, (candidate, test_commit))
        launcher |= pytest_unknown_launcher(repo, candidate, tree)
    except (GitCommandError, OSError, ValueError, UnicodeError, MemoryError, RecursionError):
        roots, loose = None, True
        if unmarked:  # an unreadable tree cannot show the marker's neighbours: refuse
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                "deletes a package marker and the candidate tree cannot be read to check it",
            ) from None
    for directory in unmarked:
        exposed = _stdlib_named_in(tree, directory)
        if exposed:
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                f"{directory + '/__init__.py' if directory else '__init__.py'!r}: deletes a "
                f"package marker, so the existing {exposed!r}, named like a standard-library "
                "module, can become an import root and replace the real module at run time",
            )
    for path, directory in named:
        if (
            _may_be_root(path, directory, loose, roots, tree)
            or (
                any(e.path == path and e.change_type == "ADD" for e in entries)
                and (launcher or _name_is_imported(path, imported, tree))
            )
            or (launcher and any(e.path == path and e.change_type == "MODIFY" for e in entries))
        ):
            raise CandidateRejected(
                "CANDIDATE_SYS_PATH_MUTATION",
                f"{path!r}: adds a file named like a standard-library module where it can be an "
                "import root, so it could replace the real module at run time",
            )
    _refuse_moved(moved, loose, launcher, roots, tree)


def _refuse_moved(
    moved: list, loose: bool, launcher: bool, roots: Any, tree: dict[str, str]
) -> None:
    """Judge ``stdlib_alias_changes`` (#2049): a launcher or a loose tree refuses each report."""
    for visible, reason, where in moved:
        shown = where if reason.endswith(UNFOLLOWED) else _import_dir(visible)
        refused = loose or launcher or reason == UNREADABLE
        if not refused and shown is not None and where is not None:
            refused = _may_be_root(visible, where, loose, roots, tree) or any(
                _fold(shown) == r for r in ("", "src", *(roots or ()))
            )
        if refused:
            raise CandidateRejected("CANDIDATE_SYS_PATH_MUTATION", reason)


def _may_be_root(path: str, directory: str, loose: bool, roots: Any, tree: dict[str, str]) -> bool:
    """Whether a standard-library-named ``path`` in ``directory`` may be in a search root."""
    return (
        directory == ""
        or _fold(directory) == "src"
        or loose
        or _fold(directory) in (roots or ())
        or "/__pycache__/" in f"/{path.casefold()}/"
        or posixpath.join(directory, "__init__.py") not in tree
    )


def _name_is_imported(path: str, imported: dict[str, set[str]], tree: dict[str, str]) -> bool:
    parts = path.split("/")
    leaf = parts[-1]
    name = parts[-2] if leaf.casefold().split(".", 1)[0] == "__init__" and len(parts) > 1 else leaf
    if name == "__pycache__" and len(parts) > 1:
        return False
    name = name.split(".", 1)[0]
    wanted = set(_keys(name))
    directory = "/".join(parts[:-1])
    for source, names in imported.items():
        source_dir = source.rpartition("/")[0]
        # A bare import in a regular package module cannot resolve a sibling as top-level.
        # Nor can one of its sub-packages: nothing puts the package directory itself in front.
        if (source_dir == directory or source_dir.startswith(directory + "/")) and posixpath.join(
            directory, "__init__.py"
        ) in tree:
            continue
        if "*" in names or wanted & names:
            return True
    return False


def _is_marker(path: str) -> bool:
    """A package marker: ``__init__`` with any loadable suffix."""
    leaf = path.rsplit("/", 1)[-1].casefold()
    return leaf.endswith(_MODULE_SUFFIXES) and leaf.split(".")[0] == "__init__"


def _stdlib_named_in(tree: dict[str, str], directory: str) -> str:
    """The first path in ``tree`` that would be a top-level import in ``directory`` and is named
    like a standard-library module (a module file, or a ``name/__init__.*`` package); else ''."""
    want = _fold(directory)
    for path in sorted(tree):
        found = _import_dir(path)  # directory names compare as the file system does
        if found is not None and _fold(found) == want:
            return path
    return ""


def _fold(name: str) -> str:
    """Compare directory names as the file system does: without case or Unicode form."""
    return unicodedata.normalize("NFC", name).casefold()


def _is_new(entry) -> bool:
    """Added, modified, renamed, copied or type-changed paths may introduce an importable name."""
    return entry.change_type in ("ADD", "MODIFY")


def _import_dir(path: str) -> str | None:
    """The directory a new file would be a top-level import in, or None when its name is not a
    standard-library module. A ``name/__init__.py`` package is judged in the directory above it."""
    parts = path.split("/")
    leaf = parts[-1]
    if not leaf.casefold().endswith(_MODULE_SUFFIXES):
        return None
    if len(parts) > 1 and parts[-2].casefold() == "__pycache__":
        name = leaf.split(".", 1)[0].casefold()
        return "/".join(parts[:-2]) if name in _NAMES else None
    if leaf.split(".")[0].casefold() == "__init__":  # package marker, any loadable suffix
        if len(parts) < 2 or parts[-2].casefold() not in _NAMES:
            return None
        return "/".join(parts[:-2])
    return "/".join(parts[:-1]) if leaf.split(".")[0].casefold() in _NAMES else None


def _tree_paths(repo, commit: str) -> dict[str, str]:
    raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
    tree: dict[str, str] = {}
    for item in raw.split(b"\0"):
        if item:
            header, path = item.split(b"\t", 1)
            tree[path.decode("utf-8", "surrogateescape")] = header.split(b" ")[2].decode("ascii")
    return tree


def _pythonpath_dirs(repo, commit: str, tree: dict[str, str]) -> frozenset[str] | None:
    """Directories named by a ``pythonpath`` setting in any configuration file of the tree, or
    None when one cannot be trusted (unreadable, over the cap, bad encoding, unparsable)."""
    found: set[str] = set()
    for path in sorted(tree):
        leaf = path.rsplit("/", 1)[-1].casefold()  # macOS volumes ignore case
        if leaf not in _CONFIGS:
            continue
        # a config the parser cannot read the shape of, or an addopts override, may name any dir
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
            values = _toml_values(text) if leaf.endswith(".toml") else _ini_values(text)
        except _CONFIG_ERRORS:
            return None
        base = path.rpartition("/")[0]
        found.update(posixpath.normpath(posixpath.join(base, v)) if v else base for v in values)
        found.update(v.rstrip("/") for v in values)  # also as written, from any rootdir
        found.update(posixpath.join(base, v).rstrip("/") for v in values if v and base)  # unfolded
    return frozenset(_fold(d) for d in found if d != ".") | ({""} if "." in found else set())


def _previous_pythonpath_dirs(repo, entries: Iterable) -> frozenset[str] | None:
    """Keep roots from base pytest configs that the candidate changed or deleted."""
    found: set[str] = set()
    for entry in entries:
        leaf = entry.path.rsplit("/", 1)[-1].casefold()
        if leaf not in _CONFIGS or entry.before_oid is None:
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", entry.before_oid).decode("utf-8")
            values = _toml_values(text) if leaf.endswith(".toml") else _ini_values(text)
        except _CONFIG_ERRORS:
            return None
        base = entry.path.rpartition("/")[0]
        found.update(
            posixpath.normpath(posixpath.join(base, value)) if value else base for value in values
        )
        found.update(value.rstrip("/") for value in values)
        found.update(posixpath.join(base, value).rstrip("/") for value in values if value and base)
    return frozenset(_fold(d) for d in found if d != ".") | ({""} if "." in found else set())


def _toml_values(text: str) -> list[str]:
    doc = tomllib.loads(text)
    tool = doc.get("tool", {})
    pytest_table = tool.get("pytest", {})
    tables = [doc.get("pytest", {}), pytest_table, pytest_table.get("ini_options", {})]
    out: list[str] = []
    for table in tables:
        if not isinstance(table, dict):
            raise TypeError("pytest table has the wrong shape")
        _refuse_override(table.get("addopts"))
        for key in _PATH_KEYS:
            value = table.get(key, [])
            if isinstance(value, list) and not all(isinstance(v, str) for v in value):
                raise TypeError("pythonpath has a non-string item")
            if not isinstance(value, (str, list)):
                raise TypeError("pythonpath has the wrong shape")
            if isinstance(value, str):
                _refuse_shell_quoting(value)
            out.extend(value.split() if isinstance(value, str) else value)
    return out


def _ini_values(text: str) -> list[str]:
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    out: list[str] = []
    for section in ("pytest", "tool:pytest"):
        if parser.has_section(section):
            _refuse_override(parser.get(section, "addopts", fallback=None))
            for key in _PATH_KEYS:
                value = parser.get(section, key, fallback="")
                _refuse_shell_quoting(value)
                out.extend(value.split())
    return out


def _refuse_override(addopts: object) -> None:
    """An ``addopts`` that can override ``pythonpath`` (``-o``, ``--override-ini``) may name any
    directory: treated like an untrusted config."""
    if addopts is not None:
        if isinstance(addopts, str):
            _refuse_shell_quoting(addopts)
        if _OVERRIDE.search(str(addopts)):
            raise ValueError("addopts may override pythonpath")


def _refuse_shell_quoting(value: str) -> None:
    """pytest reads ini-style ``pythonpath`` and ``addopts`` with shlex: quotes and backslashes
    change what a word means, and only space, tab, CR and LF split words, where ``str.split`` also
    splits on Unicode and control blanks. The gate reads plain words, so such a value is
    untrusted rather than guessed."""
    if any(c in "'\"\\" or (c.isspace() and c not in " \t\r\n") for c in value):
        raise ValueError("config value uses shell quoting")


def _startup_or_path_signal(repo, tree: dict[str, str]) -> bool:
    """Whether the tree holds a ``.pth`` / startup file, or Python source that edits the path, so
    no directory with ``__init__.py`` can be proved to be no root. Unreadable source counts. The
    scan is ``sys_path_scan``'s; only the text of a comment is ignored (#1948, ST1 and ST3)."""
    if any(p.endswith(".pth") or p.rsplit("/", 1)[-1] in _STARTUP for p in tree):
        return True
    sources = {p: o for p, o in tree.items() if p.casefold().endswith(".py")}
    first = {}
    for path, oid in sources.items():
        first.setdefault(oid, path)
    for batch in _source_batches(repo, list(first)):
        for blob in _read_source_blobs(repo, batch).values():
            if writes_import_path(blob):
                return True
    return False

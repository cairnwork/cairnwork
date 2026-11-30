"""Whether a candidate adds a path-redirect statement anywhere (#1948 SH1, SH2).

``candidate_shadow`` judges a modified module that is named like a standard-library module, or
like its own package, as a shadow whenever a changed file carries a path signal. The signal alone
is not a redirect: a comment or an unchanged ``import subprocess`` already in the base puts no
directory on ``sys.path``. A module in a regular package can only replace another module when
something puts its directory first on the search path, so the exemption there needs the change set
itself to add, remove or move no statement that names a path word, to call no helper that does,
and to touch no file other than Python source: a text or markdown file may be read by a path
write the change set does not touch.
Anything unreadable, unparseable or of another change type counts as a possible redirect.
"""

from __future__ import annotations

import ast
import configparser
import re
import tomllib
import warnings
from collections.abc import Iterable
from pathlib import Path

from cairnwork.candidate_shadow_allow import outside_allow_list
from cairnwork.candidate_shadow_redirect import redirects_search_path_syntax
from cairnwork.candidate_statements import machinery_changed
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES
from cairnwork.sys_path_names import PATH_WORDS

_WORDS = tuple(word.encode() for word in PATH_WORDS)
# Statements, anywhere in the tree, that can put a directory first on the search path.
_REDIRECT = tuple(
    word.encode()
    for word in (
        "sys.path", "syspath", "from sys import", "addsitedir", ".pth", "PYTHONPATH", "pythonpath",
        "sys.modules", "meta_path", "path_hooks", "__path__", "submodule_search_locations",
        "pytest_plugins", "environ", "putenv", "setenv",
    )
)  # fmt: skip
_CONFIGS = frozenset(name for name, _, _ in _CANDIDATES) | {"tox.ini", "setup.cfg"}
_STARTUP = frozenset({"sitecustomize.py", "usercustomize.py"})
_SYMLINK = 0o120000
_KEYS = ("pythonpath", "python_paths")
_OVERRIDE = re.compile(r"(^|\s)(-o|--override-ini)", re.IGNORECASE)


def tree_has_redirect(
    source_bytes: dict[str, bytes], paths: dict[str, str], local, local_files
) -> bool:
    """Check cached tree sources and static package exports against the shadow allow list."""
    exports: set[str] = set()
    for oid, path in paths.items():
        if not path.endswith("/__init__.py"):
            continue
        package = path.removesuffix("/__init__.py").replace("/", ".")
        try:
            tree = ast.parse(source_bytes[oid])
        except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
            continue
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                exports.add(f"{package}:{node.name}")
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                exports.update(f"{package}:{alias.asname or alias.name}" for alias in node.names)
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                exports.update(
                    f"{package}:{target.id}" for target in targets if isinstance(target, ast.Name)
                )
    return any(
        redirects_search_path(raw, local, local_files, frozenset(exports))
        for raw in source_bytes.values()
    )


def inherited_signals_only(
    repo: Path, base_commit: str | None, candidate: str, changed: dict[str, str]
) -> bool:
    """True when no changed file adds, removes or moves a statement that names a path word.

    Without a base commit nothing can be compared, so the answer is False (no exemption)."""
    if base_commit is None:
        return False
    try:
        for path, kind in changed.items():
            low = path.casefold()
            if not low.endswith(".py"):
                return False
            if kind not in {"ADD", "MODIFY", "DELETE"}:
                return False
            new = b"" if kind == "DELETE" else _blob(repo, candidate, path)
            old = None if kind == "ADD" else _blob(repo, base_commit, path)
            if machinery_changed(old, new, _WORDS, _WORDS, frozenset()):
                return False
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return False
    return True


def _blob(repo: Path, commit: str, path: str) -> bytes:
    return read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")


def redirects_search_path(
    source: bytes,
    local: frozenset[str] = frozenset(),
    files: frozenset[str] = frozenset(),
    exports: frozenset[str] = frozenset(),
) -> bool:
    """True when the file has a statement naming a way to change the search path or the import
    system, or does anything off the allow list of ``candidate_shadow_allow`` (``local`` names the
    modules of the tree); a file that cannot be parsed counts as one. Comments and plain strings
    do not."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")  # a SyntaxWarning of a file we did not change
            if machinery_changed(None, source, _REDIRECT, _REDIRECT, frozenset()):
                return True
    except (ValueError, RecursionError, MemoryError):
        return True
    return redirects_search_path_syntax(source) or outside_allow_list(source, local, files, exports)


def tree_is_quiet(
    repo: Path,
    base_commit: str | None,
    candidate: str,
    changed: dict[str, str],
    entries: Iterable[tuple[int, str, str, str]],
    redirected: bool,
) -> bool:
    """True when nothing in the whole tree (the candidate's and the test commit's), or in the change
    set, can route a package directory onto the search path: the only case where a member named
    like its package is not a shadow. A symlink that Python or pytest would read is a signal (its
    blob is only the target path, so the file it runs is never seen)."""
    entries = list(entries)
    return not (
        redirected
        or any(e[0] == _SYMLINK and _read_by_python(e[3]) for e in entries)
        or has_import_setup(repo, [(e[3], e[2]) for e in entries])
        or not inherited_signals_only(repo, base_commit, candidate, changed)
    )


def _read_by_python(path: str) -> bool:
    leaf = path.rsplit("/", 1)[-1].casefold()
    return leaf.endswith((".py", ".pyw", ".pth")) or leaf in _CONFIGS or leaf in _STARTUP


def has_import_setup(repo: Path, entries: Iterable[tuple[str, str]]) -> bool:
    """True when the tree, from ``(path, blob id)`` pairs, sets up an import root outside Python
    source or cannot be trusted not to: a ``.pth`` or startup file, an ``addopts`` override, any
    pytest ``pythonpath`` setting, or a configuration that cannot be read or parsed."""
    for path, oid in entries:
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf.endswith(".pth") or leaf in _STARTUP:
            return True
        if leaf not in _CONFIGS:
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", oid).decode("utf-8")
            if _values(text, leaf.endswith(".toml")):
                return True
        except (
            GitCommandError,
            UnicodeError,
            ValueError,
            TypeError,
            configparser.Error,
            tomllib.TOMLDecodeError,
        ):
            return True
    return False


def _values(text: str, is_toml: bool) -> list[str]:
    lowered = text.casefold()
    if _OVERRIDE.search(text):
        raise ValueError("addopts may override pythonpath")
    out: list[str] = []
    if is_toml:
        _walk(tomllib.loads(text), out)
    else:
        parser = configparser.RawConfigParser()
        parser.read_string(text)
        for section in parser.sections():
            for key in _KEYS:
                out.extend(_words(parser.get(section, key, fallback="")))
    if not out and ("pythonpath" in lowered or "python_paths" in lowered):
        raise ValueError("pythonpath is named but not as plain words")  # tox setenv, env files
    return out


def _walk(node: object, out: list[str]) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            if str(key).casefold() in _KEYS:
                items = _words(value) if isinstance(value, str) else value
                if not isinstance(items, list) or not all(isinstance(i, str) for i in items):
                    raise TypeError("pythonpath has the wrong shape")
                out.extend(items)
            else:
                _walk(value, out)


def _words(value: str) -> list[str]:
    if any(c in "'\"\\" or (c.isspace() and c not in " \t\r\n") for c in value):
        raise ValueError("config value uses shell quoting")
    return value.split()

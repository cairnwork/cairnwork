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
import shlex
import tomllib
import warnings
from collections.abc import Iterable
from pathlib import Path

from cairnwork.candidate_shadow_allow import outside_allow_list
from cairnwork.candidate_shadow_member import _name_key
from cairnwork.candidate_shadow_quiet import _bad_config, inert_filename, strict_tree_signal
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
_CONFIGS = frozenset(_name_key(name) for name, _, _ in _CANDIDATES) | {"tox.ini", "setup.cfg"}
# These formats are data or prose; Python, pytest, tox and shell runners do not load them as config.
_STARTUP = frozenset({"sitecustomize.py", "usercustomize.py"})
_SYMLINK = 0o120000
_KEYS = ("pythonpath", "python_paths")
_OVERRIDE = re.compile(r"(^|\s)(-o|--override-ini)", re.IGNORECASE)
_TOX_ENV_SETTING = re.compile(r"\b(?:set|pass)\s*_?\s*env\b", re.IGNORECASE)
_TRIPWIRE = re.compile(
    r"PYTEST_ADDOPTS|PYTEST_PLUGINS|import-mode|import_mode|override-ini|rootdir|"
    r"confcutdir|noconftest|pyargs",
    re.IGNORECASE,
)
_SAFE_ADDOPTS = frozenset(
    {
        "-q",
        "-qq",
        "-v",
        "-vv",
        "-s",
        "-x",
        "-l",
        "--strict-markers",
        "--strict-config",
        "--no-cov-on-fail",
    }
)
_SAFE_VALUE_OPTIONS = (
    re.compile(r"-r[fEsxXpPaAwN]+\Z"),
    re.compile(r"--tb=(?:auto|long|short|line|native|no)\Z"),
    re.compile(r"--durations=\d+\Z"),
    re.compile(r"--maxfail=\d+\Z"),
    re.compile(r"--color=(?:yes|no|auto)\Z"),
    re.compile(r"--cov=[A-Za-z0-9_.-]+\Z"),
    re.compile(r"--cov-report=(?:term|term-missing|xml|html|lcov)\Z"),
)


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
            low = _name_key(path)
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
        or any(e[0] == _SYMLINK for e in entries)
        or strict_tree_signal(repo, entries)
        or has_import_setup(repo, [(e[3], e[2]) for e in entries])
        or not inherited_signals_only(repo, base_commit, candidate, changed)
    )


def _read_by_python(path: str) -> bool:
    leaf = _name_key(path.rsplit("/", 1)[-1])
    return leaf.endswith((".py", ".pyw", ".pth")) or leaf in _CONFIGS or leaf in _STARTUP


def has_import_setup(repo: Path, entries: Iterable[tuple[str, str]]) -> bool:
    """True when the tree, from ``(path, blob id)`` pairs, sets up an import root outside Python
    source or cannot be trusted not to: a ``.pth`` or startup file, an ``addopts`` override, any
    pytest ``pythonpath`` setting, or a configuration that cannot be read or parsed."""
    for path, oid in entries:
        raw_leaf = path.rsplit("/", 1)[-1]
        leaf = _name_key(raw_leaf)
        if ".github" in [_name_key(part) for part in path.split("/")]:
            return True
        if _unsupported_config(path):
            return True
        if not leaf.endswith(".py"):
            try:
                raw = read_git_bytes(repo, "cat-file", "blob", oid)
                if len(raw) > 1_000_000:
                    return True
                text = raw.decode("utf-8")
            except (GitCommandError, UnicodeError, ValueError):
                return True
            if b"${{" in raw:
                return True
            if _TRIPWIRE.search(text) or _OVERRIDE.search(text):
                return True
            if leaf in {"tox.ini", "setup.cfg"} and _TOX_ENV_SETTING.search(text):
                return True
            if leaf not in _CONFIGS and leaf != "uv.lock" and not _inert_non_python(raw_leaf):
                return True
        if leaf.endswith(".pth") or leaf in _STARTUP:
            return True
        if leaf not in _CONFIGS:
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", oid).decode("utf-8")
            if leaf in {"pytest.ini", ".pytest.ini", "setup.cfg", "pyproject.toml"} and _bad_config(
                leaf, text
            ):
                return True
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


def _inert_non_python(leaf: str) -> bool:
    return inert_filename(leaf) or leaf == "py.typed"


def _values(text: str, is_toml: bool) -> list[str]:
    lowered = text.casefold()
    out: list[str] = []
    if is_toml:
        data = tomllib.loads(text)
        _walk(data, out)
        tool = data.get("tool", {})
        pytest_table = tool.get("pytest", {}) if isinstance(tool, dict) else {}
        if isinstance(tool, dict) and "pytest" in tool and not isinstance(pytest_table, dict):
            raise ValueError("unsupported [tool.pytest] table")
        if isinstance(pytest_table, dict) and pytest_table and set(pytest_table) != {"ini_options"}:
            raise ValueError("unsupported [tool.pytest] table")
        section = pytest_table.get("ini_options", {}) if isinstance(pytest_table, dict) else {}
        _check_addopts(section.get("addopts"))
    else:
        parser = configparser.RawConfigParser()
        parser.read_string(text)
        _check_addopts(parser.defaults().get("addopts"))
        for section in parser.sections():
            for key in _KEYS:
                out.extend(_words(parser.get(section, key, fallback="")))
        for section in parser.sections():
            _check_addopts(parser.get(section, "addopts", fallback=None))
    if not out and ("pythonpath" in lowered or "python_paths" in lowered):
        raise ValueError("pythonpath is named but not as plain words")  # tox setenv, env files
    return out


def _check_addopts(value: object) -> None:
    if value is None:
        return
    if isinstance(value, str):
        try:
            words = shlex.split(value)
        except ValueError as exc:
            raise ValueError("addopts cannot be parsed") from exc
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        words = []
        for item in value:
            try:
                words.extend(shlex.split(item))
            except ValueError as exc:
                raise ValueError("addopts cannot be parsed") from exc
    else:
        raise ValueError("addopts has the wrong shape")
    if any(not _safe_addopt(word) for word in words):
        raise ValueError("addopts contains an option outside the quiet allow-list")


def _safe_addopt(word: str) -> bool:
    return (
        word in _SAFE_ADDOPTS
        or word == "--cov"
        or any(pattern.fullmatch(word) for pattern in _SAFE_VALUE_OPTIONS)
    )


def _unsupported_config(path: str) -> bool:
    parts = [_name_key(part) for part in path.split("/")]
    leaf = parts[-1]
    if leaf in {"pytest.toml", ".pytest.ini", "tox.toml"}:
        return True
    return False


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

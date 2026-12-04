"""Whether a candidate adds a path-redirect statement anywhere (#1948 SH1, SH2).

``candidate_shadow`` judges a modified module that is named like a standard-library module, or
like its own package, as a shadow whenever a changed file carries a path signal. The signal alone
is not a redirect: a comment or an unchanged ``import subprocess`` already in the base puts no
directory on ``sys.path``. A module in a regular package can only replace another module when
something puts its directory first on the search path, so the exemption there needs the change set
itself to add, remove or move no statement that names a path word, to call no helper that does,
and to touch no file other than Python source. The quiet-tree floor follows the verifier's pinned
read surface: only files Python/pytest can load and retained base pytest settings affect it. If a
test source launches allowed nested pytest, root pytest configuration is readable from the
checkout and the quiet-tree exemption does not apply.
Anything unreadable, unparseable or of another change type counts as a possible redirect.
"""

from __future__ import annotations

import ast
import warnings
from collections.abc import Iterable
from pathlib import Path

from cairnwork.candidate_shadow_allow import has_nested_pytest, outside_allow_list
from cairnwork.candidate_shadow_member import _name_key
from cairnwork.candidate_shadow_quiet import strict_tree_signal
from cairnwork.candidate_shadow_redirect import redirects_search_path_syntax
from cairnwork.candidate_statements import machinery_changed
from cairnwork.candidate_txt_doctest import collected_text_paths, doctest_source
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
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
_SYMLINK = 0o120000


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
        text_doctests = collected_text_paths(repo, candidate, list(changed))
        for path, kind in changed.items():
            low = _name_key(path)
            encoding = text_doctests.get(path)
            if not low.endswith(".py") and encoding is None:
                return False
            if kind not in {"ADD", "MODIFY", "DELETE"}:
                return False
            new = b"" if kind == "DELETE" else _blob(repo, candidate, path)
            old = None if kind == "ADD" else _blob(repo, base_commit, path)
            views = [(old, new)] if low.endswith(".py") else []
            if encoding is not None:
                views.append(
                    (
                        None if old is None else doctest_source(old, encoding),
                        doctest_source(new, encoding),
                    )
                )
            if any(machinery_changed(o, n, _WORDS, _WORDS, frozenset()) for o, n in views):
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
    test_commit: str | None = None,
) -> bool:
    """Apply the verifier-read-surface floor for the member-edit exemption.

    The tree must contain no symlinks, Python redirects, startup hooks, or packaging metadata Python
    may discover. Every conftest is included in the Python redirect scan. The verifier's retained
    base settings must have no pythonpath and a safe import mode. Other non-Python files are outside
    its pinned read surface; its private ini and checkout confcutdir exclude ancestor setup files.
    A nested pytest launch reads root configuration from the checkout, so that surface is not quiet.
    """
    entries = list(entries)
    return not (
        redirected
        or any(e[0] == _SYMLINK for e in entries)
        or strict_tree_signal(repo, base_commit, entries)
        or not inherited_signals_only(repo, base_commit, candidate, changed)
        or _nested_pytest_reads_root_config(repo, test_commit or candidate, entries)
    )


def _nested_pytest_reads_root_config(repo: Path, candidate: str, entries: list) -> bool:
    """Whether any Python source launches pytest in a tree with pytest configuration."""
    configs = {
        "pytest.ini",
        ".pytest.ini",
        "pytest.toml",
        ".pytest.toml",
        "pyproject.toml",
        "setup.cfg",
        "tox.ini",
    }
    paths = {entry[3] for entry in entries}
    config_paths = {path for path in paths if path.rsplit("/", 1)[-1].casefold() in configs}
    if not config_paths:
        return False
    try:
        text_doctests = collected_text_paths(repo, candidate, list(paths))
        return any(
            (path.endswith(".py") and has_nested_pytest(_blob(repo, candidate, path)))
            or (
                path in text_doctests
                and has_nested_pytest(
                    doctest_source(_blob(repo, candidate, path), text_doctests[path])
                )
            )
            for path in paths
        )
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return True

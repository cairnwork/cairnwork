"""Source imports and program launches that make package members shadow top-level modules."""

from __future__ import annotations

import ast
import configparser
import posixpath
import re
import tomllib
from collections.abc import Iterable

from cairnwork.candidate_launch_modules import launcher_in_files
from cairnwork.candidate_path_write import writes_import_path
from cairnwork.candidate_shadow import _read_source_blobs, _source_batches
from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES
from cairnwork.test_commit_paths import _keys

_CONFIGS = frozenset(name for name, _, _ in _CANDIDATES)


def imports_and_launchers(repo, commits: Iterable[str | None]) -> tuple[dict[str, set[str]], bool]:
    """Read imports and process-launch calls from candidate and test trees; unreadable is unsafe."""
    sources: dict[str, tuple[str, bool, bool]] = {}
    commit_list = list(dict.fromkeys(filter(None, commits)))
    for index, commit in enumerate(commit_list):
        raw = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
        is_test_commit = index > 0
        for item in raw.split(b"\0"):
            if item:
                header, path = item.split(b"\t", 1)
                name = path.decode("utf-8", "surrogateescape")
                if name.casefold().endswith(".py"):
                    oid = header.split(b" ")[2].decode("ascii")
                    if not is_test_commit or name not in sources or sources[name][0] != oid:
                        sources[name] = (oid, is_test_commit, header.startswith(b"120000"))
    imported: dict[str, set[str]] = {}
    launchers = False
    trees: dict[str, ast.AST] = {}
    links: dict[str, bytes] = {}
    unique = list(dict.fromkeys(oid for oid, _, _ in sources.values()))
    for batch in _source_batches(repo, unique):
        for oid, raw in _read_source_blobs(repo, batch).items():
            for path, (source_oid, is_test, is_link) in sources.items():
                if source_oid != oid:
                    continue
                if is_link:
                    links[path] = raw
                if is_link and not _link_to_source(path, raw, sources):
                    launchers = True  # a ``.py`` link to unreadable content is unscanned code
                try:
                    tree = ast.parse(raw, filename=path)
                    names = set()
                    for node in ast.walk(tree):
                        if isinstance(node, ast.Import):
                            names.update(alias.name.split(".", 1)[0] for alias in node.names)
                        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                            names.add(node.module.split(".", 1)[0])
                    imported[path] = {key for name in names for key in _keys(name)}
                    trees[path] = tree
                    if is_test:
                        launchers |= writes_import_path(raw)
                except (SyntaxError, ValueError, UnicodeError, MemoryError, RecursionError):
                    return {"*": {"*"}}, True
    for path, raw in links.items():
        if path in trees:  # a readable link is its target's source, not its text
            target = _link_target(path, raw, sources)
            if target in trees:
                trees[path] = trees[target]
                imported[path] = imported.get(path, set()) | imported.get(target, set())
    try:
        launchers = launchers or launcher_in_files(trees)
    except (RecursionError, MemoryError):
        launchers = True  # a tree too deep to follow is unsafe
    return imported, launchers


def _link_target(path: str, target: bytes, sources: dict) -> str | None:
    text = target.decode("utf-8", "surrogateescape")
    if text.startswith("/"):
        return None
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), text))
    return resolved if resolved in sources and not resolved.startswith("..") else None


def _link_to_source(path: str, target: bytes, sources: dict) -> bool:
    """A ``.py`` symlink is scanned through its target only when that is another scanned file."""
    try:
        text = target.decode("utf-8", "surrogateescape")
    except UnicodeError:
        return False
    if text.startswith("/"):
        return False
    resolved = posixpath.normpath(posixpath.join(posixpath.dirname(path), text))
    return resolved in sources and not resolved.startswith("..")


def pytest_unknown_launcher(repo, commit: str, paths: dict[str, str]) -> bool:
    """Custom pytest collection can execute source formats this scanner cannot parse."""
    defaults = {"test_*.py", "*_test.py"}
    for path in sorted(paths):
        leaf = path.rsplit("/", 1)[-1].casefold()
        if leaf not in _CONFIGS:
            continue
        try:
            text = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").decode("utf-8")
            options = (
                _toml_pytest_options(text) if leaf.endswith(".toml") else _ini_pytest_options(text)
            )
        except (
            GitCommandError,
            OSError,
            UnicodeError,
            ValueError,
            configparser.Error,
            tomllib.TOMLDecodeError,
        ):
            return True
        for table in options:
            patterns = table.get("python_files", "test_*.py *_test.py")
            if isinstance(patterns, list):
                patterns = " ".join(patterns)
            if not isinstance(patterns, str) or set(patterns.split()) != defaults:
                return True
            addopts = table.get("addopts", "")
            if _has_doctest_addopts(addopts):
                return True
            if table.get("doctest_glob"):
                return True
    return False


def _has_doctest_addopts(addopts: object) -> bool:
    """Recognize doctest flags in pytest's string and TOML-list addopts forms."""
    if isinstance(addopts, list):
        if not all(isinstance(option, str) for option in addopts):
            return True
        addopts = " ".join(addopts)
    elif not isinstance(addopts, str):
        return bool(addopts)
    return bool(re.search(r"--doctest-(?:glob|modules)(?![\w-])|\bdoctest_glob\s*=", addopts))


def _toml_pytest_options(text: str) -> list[dict]:
    doc = tomllib.loads(text)
    tool = doc.get("tool", {})
    if not isinstance(tool, dict):
        return [{}]
    pytest = tool.get("pytest", {})
    if not isinstance(pytest, dict):
        return [{}]
    return [
        table
        for table in (doc.get("pytest", {}), pytest, pytest.get("ini_options", {}))
        if isinstance(table, dict)
    ]


def _ini_pytest_options(text: str) -> list[dict]:
    parser = configparser.RawConfigParser()
    parser.read_string(text)
    return [
        dict(parser.items(section))
        for section in ("pytest", "tool:pytest")
        if parser.has_section(section)
    ]


def _has_program_launcher(tree: ast.AST) -> bool:
    return launcher_in_files({"<source>.py": tree})

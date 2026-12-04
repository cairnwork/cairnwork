"""Select and extract collected text doctest source for candidate scanning (#2032, #2047)."""

from __future__ import annotations

import doctest
import fnmatch
import shlex
from pathlib import Path
from typing import Any

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES, PytestConfigError, _section

_DEFAULT_GLOB = "test*.txt"
_DEFAULT_ENCODING = "utf-8-sig"
_FAIL_CLOSED_GLOB = "*"
_CONFIG_NAMES = frozenset(name for name, _, _ in _CANDIDATES)
# A conftest that can change which files pytest collects as doctests: a collect hook, or the
# doctest glob / encoding / module names. A bare "doctest" (e.g. the doctest_namespace fixture) or
# pytest_configure alone does not.
_CONFTEST_MARKS = (
    b"collect_file",
    b"doctest_glob",
    b"doctestglob",
    b"doctest-glob",
    b"doctest_encoding",
    b"_pytest.doctest",
    b"_pytest import doctest",
    b"_is_doctest",
    b"_is_main_py",
    b"doctestmodule",
    b"doctestitem",
    b"doctesttextfile",
)
# doctest addopts words that never change which files are collected.
_INERT_DOCTEST_WORDS = frozenset({"--doctest-modules", "--doctest-continue-on-failure"})
_SYMLINK_MODE = "120000"
# Encodings a doctest file may be read in when the encoding is not known for sure (a doctest
# option in addopts or a conftest is not parsed here). A file with examples in any of them counts.
_PROBE_ENCODINGS = ("utf-8-sig", "latin-1", "utf-16")


def collected_text_paths(repo: Path, commit: str, paths: list[str]) -> dict[str, str]:
    """Map each changed non-.py path that pytest may collect as a doctest to its doctest encoding.

    The collection surface is every pytest config and conftest in the commit, not only the root,
    because a nested config is read for the files under it. A config or conftest that cannot be
    read, or that touches doctest in a form not parsed here, collects every changed non-.py file.
    A symlink that may be collected is refused: its blob holds only a target name."""
    modes = _tree_modes(repo, commit)
    try:
        globs, encoding = _config_surface(repo, commit, modes)
    except (GitCommandError, OSError, UnicodeError, ValueError, PytestConfigError):
        globs, encoding = {_FAIL_CLOSED_GLOB}, _DEFAULT_ENCODING
    exact = globs - {_FAIL_CLOSED_GLOB}
    collected: dict[str, str] = {}
    for path in paths:
        if path.endswith(".py") or not _collected(path, globs):
            continue
        if modes.get(path) == _SYMLINK_MODE:
            raise ValueError(f"{commit}:{path} is a symlink that pytest may collect as a doctest")
        if not _collected(path, exact) and not _has_examples(repo, commit, path, encoding):
            continue  # only the fail-closed `*` reaches it, and it holds nothing doctest runs
        collected[path] = encoding
    return collected


def _has_examples(repo: Path, commit: str, path: str, encoding: str) -> bool:
    """False for a file under the fail-closed `*` that no candidate encoding reads examples from
    (binary, or undecodable in every encoding, or no parseable example): pytest would not run
    anything from it. A file that reads examples in any encoding pytest might use stays collected.
    A blob that cannot be read here stays collected."""
    try:
        raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
    except GitCommandError:
        return True
    for candidate in dict.fromkeys((encoding, *_PROBE_ENCODINGS)):
        try:
            if doctest_source(raw, candidate):
                return True
        except (ValueError, UnicodeError):
            continue
    return False


def _tree_modes(repo: Path, commit: str) -> dict[str, str]:
    out = read_git_bytes(repo, "ls-tree", "-r", "-z", commit).decode("utf-8", "surrogateescape")
    modes: dict[str, str] = {}
    for entry in out.split("\0"):
        meta, sep, path = entry.partition("\t")
        if sep:
            modes[path] = meta.split()[0]
    return modes


def _config_surface(repo: Path, commit: str, modes: dict[str, str]) -> tuple[set[str], str]:
    """Return every doctest_glob pattern and the one doctest_encoding of the commit's configs."""
    globs = {_DEFAULT_GLOB}
    encodings: set[str] = set()
    for path, mode in modes.items():
        name = path.rsplit("/", 1)[-1]
        if name in _CONFIG_NAMES:
            if mode == _SYMLINK_MODE:
                raise ValueError(f"{path} is a symlinked pytest config")
            raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
            try:
                text = raw.decode("utf-8")
            except UnicodeDecodeError:
                # pytest does not read a config it cannot decode; only a pytest section in it can
                # change collection, so a config without one is inert (not an unknown surface)
                text = raw.decode("latin-1")
                if all(
                    _section(text, section, form, path) is None
                    for config_name, section, form in _CANDIDATES
                    if config_name == name
                ):
                    continue
                raise
            for config_name, section, form in _CANDIDATES:
                if config_name == name:
                    table = _section(text, section, form, path)
                    if table is not None:
                        _add_table(table, path.rpartition("/")[0], globs, encodings)
        elif name == "conftest.py" and mode != _SYMLINK_MODE:
            data = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").lower()
            if any(mark in data for mark in _CONFTEST_MARKS):
                globs.add(_FAIL_CLOSED_GLOB)
    if len(encodings) > 1:
        raise ValueError("pytest configs name different doctest_encoding values")
    return globs, (encodings.pop() if encodings else _DEFAULT_ENCODING)


def _add_table(
    table: dict[str, Any], config_dir: str, globs: set[str], encodings: set[str]
) -> None:
    """Add one config's patterns; a nested config's pattern also matches under its directory."""
    patterns = set(_words(table, "doctest_glob")) | _addopt_globs(_words(table, "addopts"))
    for pattern in patterns:
        globs.add(pattern)
        if config_dir:
            globs.add(f"{config_dir}/{pattern}")
    if table.get("doctest_encoding") is not None:
        value = table["doctest_encoding"]
        if not isinstance(value, str):
            raise ValueError("doctest_encoding is not a string")
        encodings.add(value.strip())


def _words(table: dict[str, Any], key: str) -> list[str]:
    """pytest's args for one key, in order: a string is shlex-split, a TOML list is taken item by
    item (and each item is split too, so no reading is missed)."""
    value = table.get(key)
    if value is None:
        return []
    if isinstance(value, list):
        if not all(isinstance(item, str) for item in value):
            raise ValueError(f"{key} has a non-string item")
        return list(value) + [word for item in value for word in shlex.split(item)]
    if not isinstance(value, str):
        raise ValueError(f"{key} is not a string or list")
    return shlex.split(value)


def _addopt_globs(words: list[str]) -> set[str]:
    values: set[str] = set()
    for index, word in enumerate(words):
        if word.startswith("--doctest-glob="):
            values.add(word.split("=", 1)[1])
        elif word == "--doctest-glob" and index + 1 < len(words):
            values.add(words[index + 1])
        elif (
            "doctest" in word
            and word not in _INERT_DOCTEST_WORDS
            and not word.startswith(("--doctest-glob", "--doctest-report"))
            and not word.endswith("no:doctest")
        ):
            values.add(_FAIL_CLOSED_GLOB)  # a doctest option this reader does not parse
    return values


def _collected(path: str, globs: set[str]) -> bool:
    base = path.rsplit("/", 1)[-1]
    if fnmatch.fnmatchcase(base, _DEFAULT_GLOB):
        return True
    return any(fnmatch.fnmatchcase(path, glob) or fnmatch.fnmatchcase(base, glob) for glob in globs)


def doctest_source(raw: bytes, encoding: str = _DEFAULT_ENCODING) -> bytes:
    """Source of the examples doctest itself runs. The text is read as pytest reads it (universal
    newlines), and examples come from the stdlib parser, so \\x0c, \\x85 and similar characters
    never split a line. Malformed examples raise ValueError (fail closed)."""
    try:
        text = raw.decode(encoding)
    except LookupError as exc:
        raise ValueError(f"unknown doctest encoding {encoding!r}") from exc
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    examples = doctest.DocTestParser().get_examples(text)
    return "".join(example.source for example in examples).encode("utf-8")

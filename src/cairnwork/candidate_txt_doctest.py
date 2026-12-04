"""Select and extract collected text doctest source for candidate scanning (#2032, #2047)."""

from __future__ import annotations

import codecs
import doctest
import encodings
import fnmatch
import pkgutil
import shlex
from encodings import aliases as _codec_aliases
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
_PROBE_HEAD = (
    "utf-8-sig",
    "latin-1",
    "utf-16",
    "utf-16-le",
    "utf-16-be",
    "utf-32",
    "utf-32-le",
    "utf-32-be",
    # EBCDIC code pages pytest may be told to read doctests in (a `>>>` is not ASCII there)
    "cp037",
    "cp273",
    "cp424",
    "cp500",
    "cp875",
    "cp1026",
    "cp1140",
    "cp1141",
    "cp1142",
    "cp1143",
    "cp1144",
    "cp1145",
    "cp1146",
    "cp1147",
    "cp1148",
    "cp1149",
)


def _stdlib_codec_names() -> tuple[str, ...]:
    """Every stdlib codec name (aliases and encodings modules). Byte-to-byte codecs are not text:
    decoding with one raises, so each such name is skipped where it is probed."""
    names = set(_codec_aliases.aliases.values())
    names.update(module.name for module in pkgutil.iter_modules(encodings.__path__))
    return tuple(sorted(names))


def _is_text_codec(name: str) -> bool:
    """True for a stdlib codec whose decode returns text (not a byte-to-byte codec, not unknown)."""
    try:
        return bool(codecs.lookup(name)._is_text_encoding)
    except LookupError:
        return False


# Every text codec pytest may be told to read a doctest file in (not a finite list).
_PROBE_ENCODINGS = tuple(
    dict.fromkeys(name for name in (*_PROBE_HEAD, *_stdlib_codec_names()) if _is_text_codec(name))
)
# Code pytest loads that may register a codec: a conftest, or a module a config names. A plugin
# module that also names an encoding (doctest_encoding, _inicache) is refused for the same reason.
_CODEC_MARKS = (b"codecs.register",)
_PLUGIN_MARKS = (b"codecs.register", b"doctest_encoding", b"_inicache")
# A `>>>` prompt in a wide encoding, for a file that no probe above reads examples from.
_WIDE_PROMPTS = tuple(
    ">>>".encode(enc) for enc in ("utf-16-le", "utf-16-be", "utf-32-le", "utf-32-be")
)


def collected_text_paths(repo: Path, commit: str, paths: list[str]) -> dict[str, tuple[str, ...]]:
    """Map each changed non-.py path that pytest may collect as a doctest to the encodings its
    examples are read in (one, unless the encoding is pinned: then every encoding that reads
    examples, each to be scanned).

    The collection surface is every pytest config and conftest in the commit, not only the root,
    because a nested config is read for the files under it. A config or conftest that cannot be
    read, or that touches doctest in a form not parsed here, collects every changed non-.py file.
    When the commit names a doctest encoding anywhere (an ini key, an addopts word, a conftest
    mark), a file whose examples read in any other encoding is refused. Otherwise the file is
    scanned in the encoding that found its examples (the default when it has any there).
    A symlink that may be collected is refused: its blob holds only a target name."""
    modes = _tree_modes(repo, commit)
    surface: list[bytes] = []
    fallback = False
    try:
        globs, encoding = _config_surface(repo, commit, modes, surface)
    except (GitCommandError, OSError, UnicodeError, ValueError, PytestConfigError):
        globs, encoding, fallback = {_FAIL_CLOSED_GLOB}, _DEFAULT_ENCODING, True
    if _changes_collection_code(paths, surface):
        globs.add(_FAIL_CLOSED_GLOB)
    pinned = fallback or encoding != _DEFAULT_ENCODING or _names_encoding(surface)
    exact = globs - {_FAIL_CLOSED_GLOB}
    collected: dict[str, tuple[str, ...]] = {}
    loads_codec = _loads_codec(repo, commit, modes, surface)
    for path in paths:
        if path.endswith(".py") or not _collected(path, globs):
            continue
        if modes.get(path) == _SYMLINK_MODE:
            raise ValueError(f"{commit}:{path} is a symlink that pytest may collect as a doctest")
        if pinned and not _is_text_codec(encoding):
            raise ValueError(f"doctest encoding {encoding!r} is not a stdlib text codec")
        if loads_codec:
            raise ValueError(f"{commit}:{path} may be read in a codec the commit registers")
        found = _example_encodings(repo, commit, path, encoding)
        if not _collected(path, exact) and not found:
            continue  # only the fail-closed `*` reaches it, and it holds nothing doctest runs
        if pinned and found and encoding not in found:
            raise ValueError(
                f"{commit}:{path} has examples in an encoding the doctest settings do not name"
            )
        if pinned and found:
            collected[path] = tuple(found)
        else:
            collected[path] = (encoding if encoding in found or not found else found[0],)
    return collected


def _example_encodings(repo: Path, commit: str, path: str, encoding: str) -> list[str]:
    """Encodings (the configured one first) in which the file reads doctest examples, one per
    distinct example text. Empty when no probe reads any, so pytest would run nothing from it. A
    blob that cannot be read here stays collected in the configured encoding. Wide-encoded
    prompts that no probe reads raise (fail closed)."""
    try:
        raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
    except GitCommandError:
        return [encoding]
    found: list[str] = []
    seen_text: set[str] = set()
    seen: set[bytes] = set()
    for candidate in dict.fromkeys((encoding, *_PROBE_ENCODINGS)):
        try:
            text = _decode(raw, candidate)
        except ValueError:
            continue
        if text in seen_text:
            continue  # the same text holds the same examples: parse it once
        seen_text.add(text)
        try:
            source = _source_of_text(text)
        except ValueError:
            continue
        if source and source not in seen:
            seen.add(source)
            found.append(candidate)
    if not found and any(prompt in raw for prompt in _WIDE_PROMPTS):
        # prompts pytest may run, in an encoding no probe reads: refuse rather than skip
        raise ValueError(f"{commit}:{path} has wide-encoded prompts no probe encoding reads")
    return found


def _names_encoding(surface: list[bytes]) -> bool:
    """True when a config or conftest names a doctest encoding in any form (ini key, addopts
    word, conftest attribute or _inicache write)."""
    return any(
        any(
            mark in data.lower()
            for mark in (b"doctest_encoding", b"doctest-encoding", b"_inicache")
        )
        for data in surface
    )


def _changes_collection_code(paths: list[str], surface: list[bytes]) -> bool:
    """True when the candidate changes code pytest loads as part of collection: a conftest, or a
    module a config or conftest names (pytest_plugins, -p). Whether the change is harmless is not
    read: a dynamic option name (setattr with a joined string) cannot be seen in the text, so every
    such change falls back to the fail-closed `*` (a conservative choice, not a per-line
    verdict)."""
    names = {path.rsplit("/", 1)[-1].casefold() for path in paths}
    if "conftest.py" in names:
        return True
    text = b"\n".join(surface).lower()
    for path in paths:
        if path.endswith(".py"):
            stem = path.rsplit("/", 1)[-1][: -len(".py")].casefold().encode()
            if stem and stem in text:
                return True
    return False


def _loads_codec(repo: Path, commit: str, modes: dict[str, str], surface: list[bytes]) -> bool:
    """True when a conftest registers a codec, or a module a config names registers one or names
    an encoding. Such a codec may be the one pytest reads doctests in, which no probe sees."""
    text = b"\n".join(surface).lower()
    for path, mode in modes.items():
        name = path.rsplit("/", 1)[-1].casefold()
        if not name.endswith(".py") or mode == _SYMLINK_MODE:
            continue
        if name == "conftest.py":
            marks = _CODEC_MARKS
        elif name[: -len(".py")].encode() in text:
            marks = _PLUGIN_MARKS
        else:
            continue
        data = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}").lower()
        if any(mark in data for mark in marks):
            return True
    return False


def _tree_modes(repo: Path, commit: str) -> dict[str, str]:
    out = read_git_bytes(repo, "ls-tree", "-r", "-z", commit).decode("utf-8", "surrogateescape")
    modes: dict[str, str] = {}
    for entry in out.split("\0"):
        meta, sep, path = entry.partition("\t")
        if sep:
            modes[path] = meta.split()[0]
    return modes


def _config_surface(
    repo: Path, commit: str, modes: dict[str, str], surface: list[bytes]
) -> tuple[set[str], str]:
    """Return every doctest_glob pattern and the one doctest_encoding of the commit's configs.
    Each config and conftest blob is also appended to `surface` (the names they may load)."""
    globs = {_DEFAULT_GLOB}
    encodings: set[str] = set()
    for path, mode in modes.items():
        name = path.rsplit("/", 1)[-1]
        if name in _CONFIG_NAMES:
            if mode == _SYMLINK_MODE:
                raise ValueError(f"{path} is a symlinked pytest config")
            raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
            surface.append(raw)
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
        elif name == "conftest.py":
            if mode == _SYMLINK_MODE:
                raise ValueError(f"{path} is a symlinked conftest that pytest may load")
            data = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
            surface.append(data)
            data = data.lower()
            if any(mark in data for mark in _CONFTEST_MARKS):
                globs.add(_FAIL_CLOSED_GLOB)
    if len(encodings) > 1:
        raise ValueError("pytest configs name different doctest_encoding values")
    return globs, (encodings.pop() if encodings else _DEFAULT_ENCODING)


def _add_table(
    table: dict[str, Any], config_dir: str, globs: set[str], encodings: set[str]
) -> None:
    """Add one config's patterns; a nested config's pattern also matches under its directory."""
    words = _words(table, "addopts")
    patterns = set(_words(table, "doctest_glob")) | _addopt_globs(words)
    for pattern in patterns:
        globs.add(pattern)
        if config_dir:
            globs.add(f"{config_dir}/{pattern}")
    if table.get("doctest_encoding") is not None:
        value = table["doctest_encoding"]
        if not isinstance(value, str):
            raise ValueError("doctest_encoding is not a string")
        encodings.add(value.strip())
    encodings.update(value for value in _addopt_encodings(words) if value)


def _addopt_encodings(words: list[str]) -> set[str]:
    """Values of `-o doctest_encoding=X` and `--override-ini doctest_encoding=X` in addopts."""
    values: set[str] = set()
    for index, word in enumerate(words):
        pair = ""
        if word in ("-o", "--override-ini") and index + 1 < len(words):
            pair = words[index + 1]
        elif word.startswith("--override-ini="):
            pair = word.split("=", 1)[1]
        elif word.startswith("-o") and not word.startswith("--"):
            pair = word[2:]
        name, _, value = pair.partition("=")
        if name.strip() == "doctest_encoding":
            values.add(value.strip())
    return values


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
    never split a line. Malformed examples and non-text or unknown encodings raise ValueError."""
    return _source_of_text(_decode(raw, encoding))


def _decode(raw: bytes, encoding: str) -> str:
    """The blob as text. A byte-to-byte or unknown codec raises ValueError, never a TypeError."""
    try:
        text = raw.decode(encoding)
    except LookupError as exc:
        raise ValueError(f"unknown doctest encoding {encoding!r}") from exc
    if not isinstance(text, str):
        raise ValueError(f"{encoding!r} is not a text encoding")
    return text


def _source_of_text(text: str) -> bytes:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    examples = doctest.DocTestParser().get_examples(text)
    return "".join(example.source for example in examples).encode("utf-8")

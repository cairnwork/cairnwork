"""Select and extract collected text doctest source for candidate scanning (#2032)."""

from __future__ import annotations

import fnmatch
import re
from pathlib import Path

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError
from cairnwork.pytest_config_files import _CANDIDATES, PytestConfigError, _section

_DEFAULT_GLOB = "test*.txt"
_PROMPT = re.compile(r"^[ \t]*(?:>>>|\.\.\.)(?: ?)(.*)$")
_ALWAYS_FOUND = {"pytest.ini", ".pytest.ini", "pytest.toml", ".pytest.toml"}


def collected_text_paths(repo: Path, commit: str, paths: list[str]) -> frozenset[str]:
    """Return changed .txt paths pytest may collect as doctests using candidate config."""
    globs = {_DEFAULT_GLOB}
    tree = (
        read_git_bytes(repo, "ls-tree", "-r", "--name-only", commit)
        .decode("utf-8", "surrogateescape")
        .splitlines()
    )
    for path, section, form in _CANDIDATES:
        if path not in tree:
            continue
        try:
            raw = read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}")
            text = raw.decode("utf-8")
            table = _section(text, section, form, path)
            if table is None and path not in _ALWAYS_FOUND:
                continue
            table = table or {}
            value = table.get("doctest_glob")
            if value:
                globs.update(value if isinstance(value, list) else str(value).split())
            addopts = str(table.get("addopts", ""))
            globs.update(_addopt_globs(addopts))
            break
        except (GitCommandError, OSError, UnicodeError, ValueError, PytestConfigError):
            # A broken config cannot reliably establish the collection surface.
            return frozenset(p for p in paths if p.casefold().endswith(".txt"))
    return frozenset(
        path
        for path in paths
        if path.casefold().endswith(".txt")
        and any(fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pattern) for pattern in globs)
    )


def _addopt_globs(addopts: str) -> set[str]:
    values: set[str] = set()
    words = addopts.split()
    index = 0
    while index < len(words):
        word = words[index]
        if word.startswith("--doctest-glob="):
            values.add(word.split("=", 1)[1])
        elif word == "--doctest-glob" and index + 1 < len(words):
            index += 1
            values.add(words[index])
        index += 1
    return values


def doctest_source(raw: bytes) -> bytes:
    """Extract Python prompt bodies; return empty for no prompts and fail closed on bad syntax."""
    text = raw.decode("utf-8")
    lines = []
    for line in text.splitlines():
        match = _PROMPT.match(line)
        if match:
            lines.append(match.group(1))
    return ("\n".join(lines) + "\n").encode() if lines else b""

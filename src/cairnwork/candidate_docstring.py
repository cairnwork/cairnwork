"""A docstring is prose only while nothing in the tree can read it (#1941, review of #2000).

A docstring without a doctest prompt binds and calls nothing, but it lives on as ``__doc__`` and a
string executor (``timeit``, ``cProfile``, ``pdb``, ``exec``) can run it or a slice of it. So it
counts as inert only when no file of the candidate tree or the test tree, of any name, extension
or case, could reach it. The scan does not trust spelling: every blob is read with NUL bytes
dropped (UTF-16/32), NFKC-folded (as Python folds identifiers) and casefolded, the bare string
statements of a file that parses as Python are blanked, and then any trace of ``doc``, of a
computed attribute or import, of building a string from parts, of reading source, of a plugin or
startup hook, or a non-UTF-8 coding cookie, keeps the strict reading main had before #1941.
False refusals fall back to main; a reader no file names (an installed library that hands out
docstrings) is the residual."""

from __future__ import annotations

import ast
import re
import unicodedata
from pathlib import Path

from cairnwork.git_read_cap import read_git_bytes
from cairnwork.gitcmd import GitCommandError

MAX_FILES = 20_000  # same tree bound as sys_path_scan
MAX_BYTES = 64 << 20  # same 64 MiB source bound as sys_path_scan

_HOT = re.compile(
    "|".join(
        (
            r"doc",  # __doc__, getdoc, docstring, pydoc, doctest
            r"getattr|attrgetter|methodcaller|operator|\bvars\b|\bdir\b|globals|locals",
            r"__(?!(?:init|name|main|future|all|version)__)\w+__",  # any other dunder
            r"\bexec\b|\beval\b|\bcompile\b|importlib|import_module|\bimp\b|runpy|\bcode\b",
            r"timeit|profile|pdb|bdb|\btrace\b|pickle|marshal|shelve|copyreg|ctypes|\bgc\b",
            r"sybil|myst|pythoncodeblockparser|codeblockparser|doctestparser|pytest_examples|pytest-examples",
            r"find_examples|evalexample|eval_example|markdown.?it|mdit|phmdoctest|pytest-markdown-docs",
            r"pytest-codeblocks|mktestdocs|byexample|scripttest|rstcheck",
            r"pytest_collect_file|pytest_pycollect_makeitem|pytest_generate_tests|pytest_collection\w*",
            r"pytest_itemcollected|pytest_runtest_\w*|from_parent|collector",
            r"\b(?:Item|File|Module)\.from_parent\b|\b(?:Item|File|Module)\s*\(",
            r"_getframe|\bf_\w+|co_consts|inspect|help|shortdescription",
            r"format|\bjoin\b|decode|codecs|\bchr\b|\bbytes\b|bytearray|replace|translate",
            r"reversed|\[\s*:\s*:|['\"]\s*(?:\+|%|\*)|(?:\+|\*)\s*\w*['\"]|['\"]\s+['\"]",
            r"\\[xuU0-7]|\\n\{",  # escapes that spell a character by number or name
            r"\bopen\b|read_text|read_bytes|\bio\b|mmap|linecache|tokenize|\bast\b|source",
            r"\.pth|sitecustomize|usercustomize|pytest_plugins|pytest11|entry_points|plugins",
            r"addopts|(?:^|\s)-p\b",
        )
    )
)
_COOKIE = re.compile(r"coding[:=]\s*([-\w.]+)")
_PLAIN = frozenset({"utf-8", "utf8", "ascii", "us-ascii", "latin-1", "iso-8859-1"})


def tree_reads_docstrings(repo: Path, commits: list[str]) -> bool:
    """True when a file of any of ``commits`` could read a docstring. Fails closed: a tree or blob
    that cannot be read counts as reading."""
    try:
        total = 0
        blobs: set[str] = set()
        for commit in commits:
            files = 0  # MAX_FILES is per tree, as in sys_path_scan
            listing = read_git_bytes(repo, "ls-tree", "-r", "-z", commit)
            for raw in listing.split(b"\0"):
                if not raw:
                    continue
                header, raw_path = raw.split(b"\t", 1)
                _, kind, oid_raw = header.split(b" ")
                path = raw_path.decode("utf-8", "surrogateescape")
                if path.casefold().endswith(".pth"):
                    return True
                if kind != b"blob":
                    return True  # gitlink: unreadable, fail closed as before
                files += 1
                if files > MAX_FILES:
                    return True
                oid = oid_raw.decode("ascii")
                if oid in blobs:
                    continue
                blob = read_git_bytes(repo, "cat-file", "blob", oid)
                total += len(blob)
                if total > MAX_BYTES:
                    return True
                blobs.add(oid)
                if _could_read(blob):
                    return True
    except (GitCommandError, OSError, ValueError, UnicodeError):
        return True
    return False


def _could_read(blob: bytes) -> bool:
    text = blob.replace(b"\0", b"").decode("utf-8", "replace")
    folded = unicodedata.normalize("NFKC", _without_prose(text)).casefold()
    plain = all(c.lower() in _PLAIN for c in _COOKIE.findall(folded))
    return not plain or _HOT.search(folded) is not None


def changed_files_may_add_docstrings(
    repo: Path, base: str, commit: str, changed: dict[str, str]
) -> bool:
    """Avoid scanning whole trees when none of the changed Python files changes a docstring."""
    for path, change_type in changed.items():
        if not path.endswith(".py"):
            continue
        try:
            new = _docstrings(read_git_bytes(repo, "cat-file", "blob", f"{commit}:{path}"))
            old = (
                ()
                if change_type == "ADD"
                else _docstrings(read_git_bytes(repo, "cat-file", "blob", f"{base}:{path}"))
            )
        except (GitCommandError, OSError, ValueError, UnicodeError):
            return True
        if new is None or old is None or new != old:
            return True
    return False


def _docstrings(source: bytes) -> tuple[str, ...] | None:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError, UnicodeError):
        return None
    values: list[str] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        value = ast.get_docstring(node, clean=False)
        if value is not None:
            values.append(value)
    return tuple(sorted(values))


def _without_prose(text: str) -> str:
    """``text`` with the bare string statements blanked when it parses as Python."""
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return text
    lines = text.splitlines(keepends=True)
    for node in ast.walk(tree):
        if not (
            isinstance(node, ast.Expr)
            and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str)
            and node.end_lineno is not None
            and node.end_col_offset is not None
        ):
            continue
        first, last = node.lineno - 1, node.end_lineno - 1
        for index in range(first, last + 1):
            line = lines[index].encode()
            start = node.col_offset if index == first else 0
            end = node.end_col_offset if index == last else len(line.rstrip(b"\r\n"))
            lines[index] = (line[:start] + b" " * (end - start) + line[end:]).decode(
                "utf-8", "replace"
            )
    return "".join(lines)

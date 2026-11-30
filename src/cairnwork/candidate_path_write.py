"""Whether one Python source may write the import path, for ``candidate_stdlib_root`` (#1948).

``candidate_stdlib_root`` asks this about every Python file of a candidate tree to decide whether
a directory with ``__init__.py`` may still be an import root. The answer is the one
``sys_path_scan.scan_sys_path_blob`` gives (a byte search for path and launcher words plus its
syntax rules), with one deliberate exception: the text of a comment does not count. A comment
cannot run, so ``# uses subprocess`` in an untouched ``tools/run.py`` no longer refuses an honest
edit of ``pkg/types.py`` (ST1: MODIFY, ST3: ADD, a package directory with ``__init__.py``). The
``#!`` that opens line 1 is no comment: ``env -S PYTHONPATH=pkg python3`` runs, so it is scanned.

Nothing else is relaxed. A word in a string, a docstring or code, every syntax rule and every
unreadable input keep the answer ``scan_sys_path_blob`` gives, so whatever main refused is still
refused. Comments are removed only when the file

- is UTF-8 (a declared source encoding other than UTF-8 is scanned as it is),
- parses, and
- parses to the same syntax tree after the comments are removed (so a removal that changed the
  meaning of the source is never used).

Four shapes that ``sys_path_scan`` does not see are refused on top of its answer, as the reviews of
#1977 required: a ``top_level_dir`` argument, ``discover`` or ``TestProgram`` (as a name, an
attribute or the string ``"discover"``), a test entry point by any spelling
(``sys_path_runners.Runners``: ``unittest.main``, ``pytest.main``), and
``from <standard-library module> import *`` when the module has no ``__all__`` that can be read
(an extension module, a missing file). The check reads the module's file; it never imports
anything, so a checked source cannot run code in the checker.

Anything wider (docstrings, strings, ``getattr``, os reads, names a repository module hands out)
is left to a later change with its own cases.
"""

from __future__ import annotations

import ast
import io
import sys
import sysconfig
import tokenize
import warnings
from pathlib import Path

from cairnwork.sys_path_runners import Runners
from cairnwork.sys_path_scan import scan_sys_path_blob

_ENTRIES = frozenset({"main", "console_main", "TestProgram"})  # of unittest and pytest
_DISCOVER = frozenset({"discover", "TestProgram"})


def writes_import_path(data: bytes) -> bool:
    """Whether ``data`` may write the import path: ``scan_sys_path_blob`` without comment text,
    or one of the extra shapes in the module docstring."""
    return scan_sys_path_blob(_without_comments(data)) is not False or _extra_shape(data)


def _extra_shape(data: bytes) -> bool:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            nodes = list(ast.walk(ast.parse(data)))
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return False  # the word search above has already judged an unreadable file
    runners = Runners()
    for node in nodes:
        runners.note(node)
    return (
        runners.run_in_process(nodes)
        or any(
            isinstance(n, ast.Attribute)
            and n.attr in _ENTRIES
            and isinstance(n.value, ast.Attribute)
            and _root(n) in runners.roots
            for n in nodes
        )
        or any(isinstance(n, ast.keyword) and n.arg == "top_level_dir" for n in nodes)
        or any(_discovers(n) for n in nodes)
        or any(
            isinstance(n, ast.ImportFrom)
            and n.level == 0
            and any(a.name == "*" for a in n.names)
            and _star_without_all(n.module or "")
            for n in nodes
        )
    )


def _discovers(node: ast.AST) -> bool:
    """A test discovery or program name: ``discover`` (also as the string ``"discover"`` of an
    ``argv``) or ``TestProgram``, as a name or an attribute."""
    if isinstance(node, ast.Name):
        return node.id in _DISCOVER
    if isinstance(node, ast.Attribute):
        return node.attr in _DISCOVER
    return isinstance(node, ast.Constant) and node.value == "discover"


def _root(node: ast.AST) -> str:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else ""


def _star_without_all(module: str) -> bool:
    """Whether ``from module import *`` binds names this scan cannot list: a standard-library
    module whose source file does not assign ``__all__``, or cannot be read (an extension module,
    a name that is no module). The file is read, never imported."""
    if module.partition(".")[0] not in sys.stdlib_module_names:
        return False
    base = Path(sysconfig.get_paths()["stdlib"]).joinpath(*module.split("."))
    try:
        for source in (base.with_suffix(".py"), base / "__init__.py"):
            if source.is_file():
                body = ast.parse(source.read_bytes()).body
                return not any(_assigns_all(n) for n in body)
    except (ValueError, OSError, SyntaxError, MemoryError, RecursionError):
        pass
    return True


def _assigns_all(node: ast.stmt) -> bool:
    if isinstance(node, ast.Assign):
        targets = node.targets
    elif isinstance(node, (ast.AugAssign, ast.AnnAssign)):
        targets = [node.target]
    else:
        return False
    return any(isinstance(t, ast.Name) and t.id == "__all__" for t in targets)


def _tree_dump(data: bytes) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # invalid escapes and the like are no answer
        return ast.dump(ast.parse(data))


def _is_shebang(tok: tokenize.TokenInfo) -> bool:
    """The ``#!`` that opens line 1 is read by the kernel and ``env`` (``env -S NAME=value``), so
    it is code for this check, not comment text."""
    return tok.start == (1, 0) and tok.string.startswith("#!")


def _without_comments(data: bytes) -> bytes:
    """``data`` with every comment removed, or ``data`` itself when that cannot be shown safe."""
    try:
        if tokenize.detect_encoding(io.BytesIO(data).readline)[0] != "utf-8":
            return data
        before = _tree_dump(data)
        lines = [line.decode("utf-8") for line in io.BytesIO(data).readlines()]
        comments = [
            tok.start + (tok.end[1],)
            for tok in tokenize.tokenize(io.BytesIO(data).readline)
            if tok.type == tokenize.COMMENT and not _is_shebang(tok)
        ]
        for row, start, end in reversed(comments):
            lines[row - 1] = lines[row - 1][:start] + lines[row - 1][end:]
        stripped = "".join(lines).encode("utf-8")
        return stripped if _tree_dump(stripped) == before else data
    except (SyntaxError, ValueError, RecursionError, MemoryError, tokenize.TokenError, IndexError):
        return data

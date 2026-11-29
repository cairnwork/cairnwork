"""Whether a redirect signal comes only from lines the candidate did not touch (#1941).

``scan_sys_path_blob`` reads the whole candidate file, so a base line such as ``import os; import
stat`` next to ``self._stat: os.stat_result = stat`` makes an honest one-line fix look like a
path redirect, and a same-named file under tests then makes ``find_shadow_file`` refuse it.
``redirect_is_inherited`` says the signal is inherited when every added, changed or removed line
(a moved line is both removed and added) is free of every word that could carry the signal:
the scanner's byte words, its name tables, any name bound by an import, names that copy such a
name (``s = sys``, ``self.rt = os``), and path or launch verbs (``path``, ``insert``, ``run``).
Every statement that does carry one of those words must also sit where it sat in the base
(same position in the same enclosing blocks, whose own headers are unchanged), so moving a line
with a signal, or flipping the block around it, is judged as new even when a line diff would call
the neighbour the moved one. The check reads raw line text, comments and strings included, and
answers False whenever it cannot be sure (unparseable or non-UTF-8 source,
a bare ``\\r``,
a non-ASCII changed line, very large files). Machinery edits and runtime shadows are judged
before this, unchanged. The caller still judges the other changed files for shadows (an added
file stays refused).
"""

from __future__ import annotations

import ast
import copy
import difflib
import re

from cairnwork.sys_path_names import (
    DYNAMIC_ATTRS,
    DYNAMIC_NAMES,
    HELD,
    HELD_IF_IMPORTED,
    IMPORT_MODULES,
    PATH_WORDS,
)
from cairnwork.sys_path_runners import RUNNERS

MAX_LINES = 20_000
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PATH_BYTES = tuple(word.casefold() for word in PATH_WORDS)
_VERBS = frozenset(
    {"path", "paths", "modules", "insert", "append", "extend", "remove", "pop", "clear", "update",
     "setdefault", "environ", "putenv", "system", "popen", "run", "call", "check_call",
     "check_output", "chdir", "startfile", "spawn", "exec"}
)  # fmt: skip
_FIXED = (
    {"sys", "os", "posix", "nt"} | _VERBS | DYNAMIC_NAMES | DYNAMIC_ATTRS | HELD | HELD_IF_IMPORTED
    | {part for module in IMPORT_MODULES for part in module.split(".")} | set(RUNNERS)
)  # fmt: skip
# words that make a file's signal a real redirect (or a way to run one), not just a module name:
# every fixed word except the four module names themselves
_STRONG = _FIXED - {"sys", "os", "posix", "nt"}


def redirect_is_inherited(old: bytes, new: bytes) -> bool:
    """True only when neither file holds a path, environment, launch or dynamic-access word (the
    signal is just a module name used as a value) and no touched line can carry a signal."""
    try:
        old_text, new_text = _text(old), _text(new)
        trees = (ast.parse(old_text), ast.parse(new_text))
    except (SyntaxError, ValueError, UnicodeError, RecursionError, MemoryError):
        return False
    if "\r" in old_text or "\r" in new_text:
        return False
    strong = {w.lstrip("_") for w in _STRONG} | _STRONG
    if not (_words(old_text) | _words(new_text)).isdisjoint(strong):
        return False  # the base may hold a real redirect: nothing in it is inherited
    whole = (old_text + "\n" + new_text).casefold()
    if any(word in whole for word in _PATH_BYTES):
        return False  # a scanner path word anywhere in either file, strings included
    old_lines, new_lines = old_text.split("\n"), new_text.split("\n")
    if max(len(old_lines), len(new_lines)) > MAX_LINES:
        return False
    touched: list[str] = []
    matcher = difflib.SequenceMatcher(None, old_lines, new_lines, autojunk=False)
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag != "equal":
            touched.extend(old_lines[i1:i2])
            touched.extend(new_lines[j1:j2])
    blob = "\n".join(touched)
    if not blob.isascii() or any(word in blob.casefold() for word in _PATH_BYTES):
        return False
    blocked = _blocked(trees)
    if not _words(blob).isdisjoint(blocked):
        return False
    return _anchors(trees[0].body, (), blocked) == _anchors(trees[1].body, (), blocked)


def _words(text: str) -> set[str]:
    found = set(_IDENT.findall(text))
    return found | {w.lstrip("_") for w in found}


_BLOCKS = ("body", "orelse", "finalbody", "handlers", "cases")


def _anchors(nodes: list[ast.stmt], path: tuple, blocked: set[str]) -> list[tuple]:
    """Where each statement that names a blocked word sits: (index, own source) of it and of every
    enclosing statement, plus the block field it is in."""
    found: list[tuple] = []
    for index, node in enumerate(nodes):
        own, blocks = copy.copy(node), []
        for field in _BLOCKS:
            if isinstance(value := getattr(node, field, None), list):
                blocks.append((field, value))
                setattr(own, field, [])
        here = (*path, (index, ast.unparse(own)))
        if not _words(here[-1][1]).isdisjoint(blocked):
            found.append(here)
        for field, block in blocks:
            found.extend(_anchors(block, (*here, field), blocked))
    return found


def _text(data: bytes) -> str:
    return data.decode("utf-8")


def _blocked(trees: tuple[ast.Module, ast.Module]) -> set[str]:
    """Names that carry the signal in either file: the fixed tables, names an import binds, and
    names assigned from them, to a fixed point."""
    blocked = set(_FIXED)
    for tree in trees:
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    blocked.update(alias.name.split("."))
                    blocked.add(alias.asname or alias.name)
            elif isinstance(node, ast.ImportFrom):
                blocked.update((node.module or "").split("."))
                for alias in node.names:
                    blocked.update((alias.name, alias.asname or alias.name))
    grew = True
    while grew:
        before = len(blocked)
        for tree in trees:
            for node in ast.walk(tree):
                for source, target in _flows(node):
                    if _names(source) & blocked:
                        blocked.update(_names(target))
        grew = len(blocked) > before
    return blocked | {w.lstrip("_") for w in blocked}


def _flows(node: ast.AST) -> list[tuple[ast.AST, ast.AST]]:
    """(value, target) pairs by which a value reaches a name or attribute."""
    if isinstance(node, ast.Assign):
        return [(node.value, t) for t in node.targets]
    if isinstance(node, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and node.value:
        return [(node.value, node.target)]
    if isinstance(node, (ast.For, ast.AsyncFor, ast.comprehension)):
        return [(node.iter, node.target)]
    if isinstance(node, (ast.With, ast.AsyncWith)):
        return [(i.context_expr, i.optional_vars) for i in node.items if i.optional_vars]
    return []


def _names(node: ast.AST) -> set[str]:
    """Names a node binds or reads; for an attribute target only the attribute (not ``self``)."""
    if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
        return {node.attr}
    found: set[str] = set()
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name):
            found.add(sub.id)
        elif isinstance(sub, ast.Attribute):
            found.add(sub.attr)
    return found

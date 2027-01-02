"""A test name defined more than once in one scope: the later ``def`` or ``class`` replaces the
earlier one, so pytest collects only the last and a node id names only the last. A test commit
that adds or changes an earlier one is refused, as no verifier can run it."""

from __future__ import annotations

import ast

from cairnwork.deferred_nodes import _DEFS, _base_name, _digest
from cairnwork.deferred_overlay import TestCommitRejected

_ACCESSORS = ("getter", "setter", "deleter")


def refuse_repeated(path: str, tree: ast.Module, old: ast.Module) -> None:
    """DEFERRED_TESTS_UNREADABLE when a replaced test of ``path`` is new or changed. One that is
    unchanged, or gone (renamed, removed), is not refused; nor is one the base file holds as it is
    and a new definition now replaces: P2P refuses that when a base test is lost (#1127)."""
    if changed := repeated(tree) - repeated(old, every=True):
        names = ", ".join(sorted({name for name, _ in changed}))
        raise TestCommitRejected(
            "DEFERRED_TESTS_UNREADABLE",
            f"{path}: defined more than once in the same scope: {names}; only the last definition"
            " runs, and an earlier one is new or changed. Give each test its own name",
        )


def repeated(tree: ast.Module, every: bool = False) -> frozenset[tuple[str, str]]:
    """(dotted name, digest) of each test function, test method or test class that a later ``def``
    or ``class`` of the same name replaces, at module level or in a class body, at any depth;
    with ``every``, of the tests nothing replaces too."""
    found: set[tuple[str, str]] = set()
    _scan(tree.body, "", {}, found, every)
    return frozenset(found)


def _scan(
    body: list[ast.stmt],
    prefix: str,
    outer: dict[str, tuple[str, bool]],
    found: set[tuple[str, str]],
    every: bool,
) -> None:
    """``outer``: the classes seen so far, name -> (digest with its bases', is it a TestCase)."""
    seen = dict(outer)
    named = [item for item in body if isinstance(item, (*_DEFS, ast.ClassDef))]
    later: dict[str, ast.stmt] = {}
    replaced = set()
    for item in reversed(named):
        if item.name in later and not _accessor(later[item.name], item.name):
            replaced.add(id(item))
        later[item.name] = item
    for item in named:
        text, test = ast.dump(item), item.name.startswith("test")
        if isinstance(item, ast.ClassDef):
            bases = [_base_name(base) for base in item.bases]
            known = [seen[base] for base in bases if base in seen]
            case = any(b.endswith("TestCase") for b in bases) or any(
                is_case for _, is_case in known
            )
            test = case or item.name.startswith("Test")
            text += "".join(digest for digest, _ in known)  # the tests it inherits
            _scan(item.body, f"{prefix}{item.name}.", seen, found, every)
            seen[item.name] = (_digest(text), case)
        if test and (every or id(item) in replaced):
            found.add((prefix + item.name, _digest(text)))


def _accessor(item: ast.stmt, name: str) -> bool:
    """``@name.setter`` and the like: it extends the earlier property, it does not replace it."""
    return isinstance(item, _DEFS) and any(
        isinstance(d, ast.Attribute) and d.attr in _ACCESSORS and _base_name(d.value) == name
        for d in item.decorator_list
    )

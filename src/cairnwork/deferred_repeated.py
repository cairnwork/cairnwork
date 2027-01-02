"""A test name defined more than once in one scope: the later ``def`` or ``class`` replaces the
earlier one, so pytest collects only the last and a node id names only the last. A test commit
that adds or changes an earlier one is refused, as no verifier can run it."""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

from cairnwork.deferred_aliases import _NAMESPACE, _rebound, class_aliases, imported_only
from cairnwork.deferred_nodes import _DEFS, _base_name
from cairnwork.deferred_overlay import TestCommitRejected

_ACCESSORS = ("getter", "setter", "deleter")
_NO_TEST = {"pytest.fixture", "typing.overload", "typing_extensions.overload"}
_BLOCKS = (ast.If, ast.For, ast.While, ast.With, ast.Try, ast.TryStar, ast.Match)


def refuse_repeated(path: str, tree: ast.Module, old: ast.Module) -> None:
    """DEFERRED_TESTS_UNREADABLE when a replaced test of ``path`` is new or changed. One that is
    unchanged, or gone (renamed, removed), is not refused; nor is one the base file holds as it is
    and a new definition now replaces: P2P refuses that when a base test is lost (#1127)."""
    if not (now := repeated(tree)):
        return
    if changed := now - repeated(old, every=True):
        names = ", ".join(sorted({name for name, _ in changed}))
        raise TestCommitRejected(
            "DEFERRED_TESTS_UNREADABLE",
            f"{path}: defined more than once in the same scope: {names}; only the last definition"
            " runs, so an earlier one the base file does not hold as it is never does. Give each"
            " test its own name",
        )


def repeated(tree: ast.Module, every: bool = False) -> frozenset[tuple[str, str]]:
    """(dotted name, dump) of each test function, test method or test class that a later ``def``
    or ``class`` of the same name replaces, at module level or in a class body, at any depth, and
    of each test only the replaced class inherits in the file; with ``every``, of the tests nothing
    replaces too. Only these are dumped: a helper's depth is no matter (as in test_functions)."""
    rows: list[_Row] = []
    _scan(tree.body, "", {}, _Names(tree), rows)
    found: set[tuple[str, str]] = set()
    for row in rows:
        if every or row.live is not None:
            found.add((row.name, ast.dump(row.item)))
            lost = [t for t in row.inherited if every or id(t) not in (row.live or ())]
            found.update((row.name, "inherited " + ast.dump(t)) for t in lost)
    return frozenset(found)


@dataclass(frozen=True)
class _Row:
    name: str
    item: ast.stmt
    inherited: list[ast.stmt]
    live: set[int] | None  # replaced: the ids of the tests the last definition holds


@dataclass(frozen=True)
class _Class:
    case: bool = False
    tests: dict[str, ast.stmt | None] = field(default_factory=dict)  # None: the name is no test
    properties: frozenset[str] = frozenset()


def _scan(
    body: list[ast.stmt], prefix: str, outer: dict[str, _Class], names: _Names, rows: list[_Row]
) -> _Class:
    """The tests and properties ``body`` ends up binding; ``outer``: the classes seen so far."""
    seen, aliases = dict(outer), class_aliases(body)
    bound: dict[str, ast.stmt | None] = {}
    properties: set[str] = set()
    held: list[tuple[ast.stmt, list[ast.stmt]]] = []
    last: dict[str, tuple[ast.stmt, _Class]] = {}
    for item in body:
        if not isinstance(item, (*_DEFS, ast.ClassDef)):
            continue
        name, made, inherited = item.name, _Class(), []
        if isinstance(item, ast.ClassDef):
            bases = [b.id for b in item.bases if isinstance(b, ast.Name)]
            known = [aliases.get(id(item), {}).get(b, b) for b in bases]
            parents = [seen[b] for b in known if b in seen]
            own = _scan(item.body, f"{prefix}{name}.", seen, names, rows)
            tests: dict[str, ast.stmt | None] = {}
            for parent in reversed(parents):
                tests |= parent.tests
            inherited = [t for n, t in tests.items() if t is not None and n not in own.tests]
            case = any(_base_name(b).endswith("TestCase") for b in item.bases)
            made = _Class(
                case or any(p.case for p in parents),
                tests | own.tests,
                frozenset() if item.decorator_list or item.keywords else own.properties,
            )
            seen[name], test = made, made.case or name.startswith("Test")
            properties.discard(name)
        else:
            seen.pop(name, None)
            is_property = names.makes_property(item, properties, seen)
            (properties.add if is_property else properties.discard)(name)
            test = name.startswith("test") and not is_property and not names.discards(item)
            if name.startswith("test"):
                bound[name] = item if test else None
        last[name] = (item, made)
        if test:
            held.append((item, inherited))
    for item, inherited in held:
        final, holds = last[item.name]
        live = None if final is item else {id(t) for t in holds.tests.values()}
        rows.append(_Row(prefix + item.name, item, inherited, live))
    return _Class(tests=bound, properties=frozenset(properties))


class _Names:
    """What a decorator of the file surely is. Nothing is sure of a name bound twice or in a
    block, or in a file that names a way to write a namespace at run time: then the function it
    decorates counts as a test."""

    def __init__(self, tree: ast.Module) -> None:
        nodes = list(ast.walk(tree))
        rebound = _rebound(tree)
        self._sure = rebound is not None and not any(map(_writes_names, nodes))
        origins: dict[str, set[str]] = {}
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                for a in node.names:
                    bound = (a.asname or a.name).split(".")[0]
                    origins.setdefault(bound, set()).add(_origin(node, a))
        top = imported_only(tree)
        self._imports = {n: min(o) for n, o in origins.items() if n in top and len(o) == 1}
        self._stored = {n.attr for n in nodes if isinstance(n, ast.Attribute) and _written(n)}
        self._stored |= {n.id for n in nodes if isinstance(n, ast.Name) and _written(n)}
        self._stored |= origins.keys() - self._imports.keys()
        blocks = [n for n in tree.body if isinstance(n, _BLOCKS)]
        blocks += [
            n
            for c in nodes
            if isinstance(c, ast.ClassDef)
            for n in c.body
            if isinstance(n, _BLOCKS)
        ]
        inner = (n for block in blocks for n in ast.walk(block))
        self._stored |= {n.name for n in inner if isinstance(n, (*_DEFS, ast.ClassDef))}
        self._builtin = "property" not in (rebound or set()) | origins.keys() | self._stored

    def discards(self, item: ast.stmt) -> bool:
        """``@pytest.fixture`` or ``@typing.overload`` outermost: what it makes is no test."""
        first = _outermost(item)
        first = first.func if isinstance(first, ast.Call) else first
        root, _, rest = _dotted(first).partition(".")
        origin = ".".join(filter(None, (self._imports.get(root), rest)))
        return self._sure and origin in _NO_TEST and not self._stored & {root, *rest.split(".")}

    def makes_property(self, item: ast.stmt, here: set[str], classes: dict[str, _Class]) -> bool:
        """``@property`` outermost, or an accessor of a property of this scope or of an earlier
        class: pytest calls no property."""
        *of, last = _dotted(_outermost(item)).split(".")
        if not self._sure or not self._builtin or self._stored & {*of, last}:
            return False
        if not of:
            return last == "property"
        if last not in _ACCESSORS or len(of) > 2:
            return False
        if len(of) == 1:
            return of[0] in here
        return of[1] in classes.get(of[0], _Class()).properties


def _writes_names(node: ast.AST) -> bool:
    name = getattr(node, "id", getattr(node, "attr", getattr(node, "name", None)))
    name = node.value if isinstance(node, ast.Constant) else name
    return isinstance(name, str) and name.split(".")[0] in _NAMESPACE


def _written(node: ast.Attribute | ast.Name) -> bool:
    return isinstance(node.ctx, (ast.Store, ast.Del))


def _origin(node: ast.Import | ast.ImportFrom, alias: ast.alias) -> str:
    if isinstance(node, ast.ImportFrom):
        return "." * node.level + f"{node.module or ''}.{alias.name}"
    return alias.name if alias.asname else alias.name.split(".")[0]


def _outermost(item: ast.stmt) -> ast.expr | None:
    return next(iter(getattr(item, "decorator_list", ())), None)


def _dotted(node: ast.expr | None) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join([node.id, *reversed(parts)]) if isinstance(node, ast.Name) else ""

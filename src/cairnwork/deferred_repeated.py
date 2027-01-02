"""A test name defined more than once in one scope: the later ``def`` or ``class`` replaces the
earlier one, so pytest collects only the last and a node id names only the last. A test commit
that adds or changes an earlier one is refused, as no verifier can run it."""

from __future__ import annotations

import ast
from collections import Counter
from collections.abc import Container, Iterable, Iterator

from cairnwork.deferred_aliases import _NAMESPACE, _rebound
from cairnwork.deferred_overlay import TestCommitRejected

_Def = ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef
_ACCESSORS = {"getter", "setter", "deleter"}
# decorators whose result pytest does not collect: name -> the modules it comes from
_NO_TEST = {"fixture": {"pytest"}, "overload": {"typing", "typing_extensions"}}
_WORDS = {"property", *_NO_TEST}
_DOUBT = (_NAMESPACE | {"__code__", "_pytest"}) - {"setattr"}  # may change them at run time


def refuse_repeated(
    path: str, tree: ast.Module, old: ast.Module, local: Container[str] = frozenset()
) -> None:
    """DEFERRED_TESTS_UNREADABLE when a replaced test of ``path`` is new or changed. One that is
    unchanged, or gone (renamed, removed), is not refused; nor is one the base file holds as it is
    and a new definition now replaces: P2P refuses that when a base test is lost (#1127).
    ``local``: the names the test commit's tree may give a top-level module (``local_names``)."""
    if not (now := repeated(tree, local)):
        return
    if changed := now - definitions(old, {name for name, _ in now}):
        names = ", ".join(sorted({name for name, _ in changed}))
        raise TestCommitRejected(
            "DEFERRED_TESTS_UNREADABLE",
            f"{path}: defined more than once in the same scope: {names}; only the last definition"
            " runs, and an earlier one is not in the base file as it is here. Give each test its"
            " own name",
        )


def repeated(tree: ast.Module, local: Container[str] = frozenset()) -> set[tuple[str, str]]:
    """(dotted name, dump) of each test function, test method or test class that a later ``def``
    or ``class`` of the same name replaces, at module level or in a class body, at any depth, and
    of each test such a class may inherit in the file, run elsewhere or not. Only these are
    dumped, so a helper's depth is no matter (as in test_functions)."""
    found: set[tuple[str, str]] = set()
    file = _File(tree, local)
    for prefix, owner, defs in _scopes(tree):
        last = {item.name: item for item in defs}
        for at, item in enumerate(defs):
            if last[item.name] is not item and file.is_test(item, owner, defs[:at]):
                found |= file.dumps(prefix + item.name, item)
    return found


def definitions(tree: ast.Module, names: Container[str]) -> set[tuple[str, str]]:
    """The same of every definition of ``names``, replaced or not, a test or not."""
    file, scopes = _File(tree), _scopes(tree)
    rows = ((prefix + item.name, item) for prefix, _, defs in scopes for item in defs)
    return {dump for name, item in rows if name in names for dump in file.dumps(name, item)}


def _scopes(
    node: ast.Module | ast.ClassDef, prefix: str = ""
) -> Iterator[tuple[str, ast.ClassDef | None, list[_Def]]]:
    """(name prefix, class, its ``def`` and ``class`` statements) of the module and each class."""
    defs = [item for item in node.body if isinstance(item, _Def)]
    yield prefix, node if isinstance(node, ast.ClassDef) else None, defs
    for item in defs:
        if isinstance(item, ast.ClassDef):
            yield from _scopes(item, f"{prefix}{item.name}.")


class _File:
    """What the names of one file may reach, and the few decorators surely known to make no test:
    those of ``_NO_TEST`` and a property's, each in its usual spelling. Any doubt makes a test."""

    def __init__(self, tree: ast.Module, local: Container[str] = frozenset()) -> None:
        self._top, self._local, nodes = tree.body, local, list(ast.walk(tree))
        self._classes: dict[str, list[ast.ClassDef]] = {}
        self._reads: dict[str, set[str]] = {}
        for node in nodes:
            if isinstance(node, ast.ClassDef):
                self._classes.setdefault(node.name, []).append(node)
                self._reads.setdefault(node.name, set()).update(_names(node.bases))
            elif isinstance(node, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and node.value:
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                for name in _names(targets):
                    self._reads.setdefault(name, set()).update(_names([node.value]))
        self._bound = _bound(nodes)
        star = _rebound(tree) is None
        self._property = not star and not self._bound["property"] and not _writes_names(nodes)
        self._imports = self._property and not _sets_names(nodes)

    def dumps(self, name: str, item: _Def) -> set[tuple[str, str]]:
        found = {(name, ast.dump(item))}
        if isinstance(item, ast.ClassDef):
            for base in self._reached(item):
                for test in base.body:
                    if isinstance(test, _Def) and test.name.startswith("test"):
                        found.add((name, f"may inherit {base.name}." + ast.dump(test)))
        return found

    def is_test(self, item: _Def, owner: ast.ClassDef | None, before: list[_Def]) -> bool:
        if isinstance(item, ast.ClassDef):
            names = _names(item.bases) | self._reached_names(item)
            return item.name.startswith("Test") or any(n.endswith("TestCase") for n in names)
        if not item.name.startswith("test"):
            return False
        if owner is not None:
            if not self._plain(owner):
                return True
            if self._property and self._is_property(item, owner, before):
                return False
        return not (self._imports and self._discards(item))

    def _reached_names(self, item: ast.ClassDef) -> set[str]:
        seen: set[str] = set()
        names = _names(item.bases)
        while names:
            seen |= names
            names = {n for name in names for n in self._reads.get(name, ())} - seen
        return seen

    def _reached(self, item: ast.ClassDef) -> list[ast.ClassDef]:
        """Every class of the file ``item`` may inherit from, by name, in no order."""
        return [c for n in self._reached_names(item) for c in self._classes.get(n, ())]

    def _plain(self, item: ast.ClassDef) -> bool:
        """No metaclass or class decorator: every base is ``object`` or an earlier class of the
        file, bound once, that is plain too."""
        if item.decorator_list or item.keywords or getattr(item, "type_params", None):
            return False
        for base in item.bases:
            if not isinstance(base, ast.Name):
                return False
            if base.id == "object" and not self._bound["object"]:
                continue
            known = self._classes.get(base.id, [])
            if self._bound[base.id] != 1 or not known or known[0].lineno >= item.lineno:
                return False
            if not self._plain(known[0]):
                return False
        return True

    def _is_property(self, item: _Def, owner: ast.ClassDef, before: list[_Def]) -> bool:
        """``@property`` outermost, or ``@name.setter`` and the like right after one of its own
        name in the same class body, where nothing else binds that name."""
        direct = Counter(d.name for d in owner.body if isinstance(d, _Def))
        if _bound(ast.walk(owner))[item.name] != direct[item.name]:
            return False
        held = False
        for d in (d for d in (*before, item) if d.name == item.name):
            first = d.decorator_list[0] if d.decorator_list else None
            held = (isinstance(first, ast.Name) and first.id == "property") or (
                held
                and isinstance(first, ast.Attribute)
                and first.attr in _ACCESSORS
                and isinstance(first.value, ast.Name)
                and first.value.id == item.name
            )
        return held

    def _discards(self, item: _Def) -> bool:
        """``@pytest.fixture``, ``@fixture``, ``@typing.overload`` or ``@overload`` outermost,
        called or not, its first name bound once, by a top-level import under its own name."""
        first = item.decorator_list[0] if item.decorator_list else None
        first = first.func if isinstance(first, ast.Call) else first
        root = first.value if isinstance(first, ast.Attribute) else first
        if not isinstance(root, ast.Name) or self._bound[root.id] != 1:
            return False
        word = first.attr if isinstance(first, ast.Attribute) else root.id
        for stmt in self._top:
            if isinstance(first, ast.Attribute) and isinstance(stmt, ast.Import):
                modules = {a.name for a in stmt.names if a.name == root.id and not a.asname}
            elif isinstance(first, ast.Name) and isinstance(stmt, ast.ImportFrom):
                named = any(a.name == word and not a.asname for a in stmt.names)
                modules = {stmt.module or ""} if named and not stmt.level else set()
            else:
                continue
            if any(m in _NO_TEST.get(word, ()) and m not in self._local for m in modules):
                return True
        return False


def _names(nodes: Iterable[ast.expr]) -> set[str]:
    """Every name and attribute the expressions spell."""
    found = [n for node in nodes for n in ast.walk(node)]
    return {n.id for n in found if isinstance(n, ast.Name)} | {
        n.attr for n in found if isinstance(n, ast.Attribute)
    }


def _bound(nodes: Iterable[ast.AST]) -> Counter[str]:
    """How often each name is bound among ``nodes``, in any scope and by any statement."""
    times: Counter[str] = Counter()
    for node in nodes:
        if isinstance(node, _Def):
            times[node.name] += 1
        elif isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            times[node.id] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            times.update(node.names)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar, ast.ExceptHandler)) and node.name:
            times[node.name] += 1
        elif isinstance(node, ast.MatchMapping) and node.rest:
            times[node.rest] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            times.update((a.asname or a.name).split(".")[0] for a in node.names)
    return times


def _writes_names(nodes: list[ast.AST]) -> bool:
    """Something may give one of ``_WORDS`` another value at run time: a way to write a namespace,
    a write to an attribute of that name, or its name in a string or as an argument's."""
    for node in nodes:
        name = _named(node)
        if isinstance(node, ast.Constant):
            if name.split(".")[-1] in _WORDS:
                return True
        elif isinstance(node, ast.keyword) and node.arg in _WORDS:
            return True
        elif isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            if node.attr in _WORDS:
                return True
        if not _DOUBT.isdisjoint(name.split(".")):
            return True
    return False


def _sets_names(nodes: list[ast.AST]) -> bool:
    """Something may set an attribute of a module by a name it does not spell out: any mention of
    ``setattr`` but a call like ``setattr(x, "name", v)`` or ``patch.setattr("a.name", v)``."""
    spelled: set[int] = set()
    for node in nodes:
        if isinstance(node, ast.Call) and len(node.args) in (2, 3) and not node.keywords:
            name = node.args[-2]
            if isinstance(name, ast.Constant) and isinstance(name.value, str):
                spelled.add(id(node.func))
    return any(
        _named(node) in ("setattr", "__setattr__") and id(node) not in spelled for node in nodes
    )


def _named(node: ast.AST) -> str:
    """The name a node reads, writes or spells in a string; empty for none."""
    for field in ("id", "attr", "name", "module", "value"):
        if isinstance(name := getattr(node, field, None), str):
            return name
    return ""

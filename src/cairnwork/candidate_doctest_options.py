"""Invariant 1 of the doctest launch gate's closure: a ``getoption`` value is never bound (#2044).

``Config.getoption`` / ``getvalue`` / ``getvalueorskip`` return pytest's own objects. For a list
option that object is LIVE: ``getoption('-o')`` is the ``override_ini`` list pytest reads later, so
appending to it switches doctests on. Round 1 of #2094 tried to tell safe option names from
aliases (``-o``, ``--override-ini``, a plugin's alias, a future one) and was bypassed by the next
spelling, receiver or call form. This rule does not look at the option name at all. It looks at
where the returned object goes, and allows only positions that cannot keep or hand it on:

* an operand of a ``Compare`` whose other operands are literal constants (a non-literal operand
  could be an object whose ``__eq__`` / ``__contains__`` receives the value),
* the value of an f-string ``FormattedValue``,
* the test of ``If`` / ``While`` / ``IfExp`` / ``Assert``,
* an operand of ``not``, or of ``and`` / ``or`` when that ``BoolOp`` is itself in one of these
  positions (``x = getoption('-o') or []`` binds the value, so the ``BoolOp`` is followed up),
* the sole argument of ``str`` / ``bool`` / ``int`` / ``repr`` / ``len`` when the file never binds
  that name (a ``def str(v)`` would receive the value).

Every other use fails closed: assigned, returned, yielded, passed to any other call
(``operator.iadd``), an attribute or subscript on it (``.append``), starred, a ``match`` subject,
a comprehension iterable, a walrus, and a getter that is not called on the spot
(``g = config.getoption``). Because a position is either in the short list above or refused, a
new receiver (``request.config``), keyword (``name=``), alias or helper is covered without being
named. The getters are matched by name on any receiver, so a plain function called ``getoption``
is held to the same rule.

Cost (false refusals): ``return request.config.getoption('runslow')`` in a fixture,
``match config.getoption('verbose')``, ``x = config.getoption('n')`` - write the read as a test
or comparison instead. Capability ceiling: the same rule is not applied to ``config.option.<dest>``
(candidate_doctest_names.py refuses reserved and private dests there) nor to other live pytest
objects (``config.args``, ``invocation_params``) beyond the names refused in that module.
"""

from __future__ import annotations

import ast

GETTERS = frozenset({"getoption", "getvalue", "getvalueorskip"})
_READERS = frozenset({"str", "bool", "int", "repr", "len"})
_TESTS = (ast.If, ast.While, ast.IfExp, ast.Assert)


def _parents(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _constant(node: ast.AST) -> bool:
    if isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        return all(isinstance(item, ast.Constant) for item in node.elts)
    return isinstance(node, ast.Constant)


def _bound_names(tree: ast.AST) -> set[str]:
    """Every name ``tree`` binds in any form other than a plain load (def, class, argument,
    import, store, global): a reader builtin among them is not trusted."""
    found: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            found.add(node.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            found.add(node.name)
        elif isinstance(node, ast.arg):
            found.add(node.arg)
        elif isinstance(node, ast.alias):
            found.add((node.asname or node.name).split(".")[0])
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            found.update(node.names)
        elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
            found.add(node.name)
    return found


def _read_only(node: ast.AST, parents: dict, shadowed: set[str]) -> bool:
    """True when the value of ``node`` is consumed where it cannot be kept (module docstring)."""
    parent = parents.get(id(node))
    if isinstance(parent, ast.Compare):
        others = [parent.left, *parent.comparators]
        return all(other is node or _constant(other) for other in others)
    if isinstance(parent, ast.FormattedValue):
        return parent.value is node
    if isinstance(parent, _TESTS):
        return parent.test is node
    if isinstance(parent, ast.UnaryOp):
        return isinstance(parent.op, ast.Not)
    if isinstance(parent, ast.BoolOp):
        return _read_only(parent, parents, shadowed)
    if isinstance(parent, ast.Call) and isinstance(parent.func, ast.Name):
        return (
            parent.func.id in _READERS
            and parent.func.id not in shadowed
            and parent.args == [node]
            and not parent.keywords
        )
    return False


def getter_value_unsafe(tree: ast.Module) -> bool:
    """True when a getter or its value is used outside a read-only position: fail closed."""
    parents = _parents(tree)
    shadowed = _bound_names(tree) & _READERS
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute):
            name = node.attr
        elif isinstance(node, ast.Name):
            name = node.id
        else:
            continue
        if name not in GETTERS:
            continue
        call = parents.get(id(node))
        if not (isinstance(call, ast.Call) and call.func is node):
            return True  # a bound method or a getter passed around
        if not _read_only(call, parents, shadowed):
            return True
    return any(
        isinstance(node, ast.alias) and (node.asname or node.name).split(".")[-1] in GETTERS
        for node in ast.walk(tree)
    )

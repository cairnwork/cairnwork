"""Which parameter names may be trusted not to be ``sys`` (#1948): default untrusted.

``<name>.path`` is an ordinary attribute only when ``<name>`` is a parameter that nothing in the
file can have handed the ``sys`` module. Everything not proven so stays on the any-receiver rule
(every ``<x>.path`` counts). The proof is deliberately small and file-wide, by name:

* the name is only ever bound as a plain positional parameter of a ``def`` (no default; never a
  keyword-only, ``*args`` or lambda parameter, an assignment, loop or ``with`` target, import,
  walrus, ``case`` capture, ``def`` or ``class`` name; a ``**kw`` name is a dict and is never
  ``sys``); and
* the file reaches ``sys`` in no way except reading ``sys.<attr>`` (that is not itself handed to
  a call). A bare ``sys`` (or alias) used any other way (call argument, return, container,
  conditional, lambda, stored alias, store to a ``sys`` attribute) gives up and trusts nothing,
  as does ``os.sys``, ``from x import sys``, ``from x import *``, ``getattr(x, 'sys')``,
  ``inspect.getmodule``, ``sys.modules`` and the like, and a ``sys.<attr>`` handed to any call
  (it may return the module: ``getmodule(sys.exit)``).

This is a second layer: dynamic ways to get the module (``__import__('sys')``,
``importlib.import_module``, ``vars(os)['sys']``, ``os.__dict__``, ``exec(...)``, ``__self__``,
frame access) are refused earlier by the machinery-word check of ``candidate_sys_path``; the
proof relies on that and does not repeat it.
"""

from __future__ import annotations

import ast
from collections import Counter

_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
# ``sys`` attributes that give back ``sys`` itself or its namespace.
_RISKY_ATTRS = frozenset(
    {
        "modules", "__dict__", "__spec__", "__loader__", "__getattribute__", "meta_path",
        "_getframe", "_current_frames",
    }
)  # fmt: skip


class _Facts:
    """Bindings and definitions of one file."""

    def __init__(self, tree: ast.Module) -> None:
        self.parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        self.other: Counter[str] = Counter()  # bindings that are not parameters
        self.good: set[str] = set()  # parameter names with a trustable binding
        self.bad: set[str] = set()  # parameter names with any other kind of binding
        for node in ast.walk(tree):
            self._census(node)

    def _census(self, node: ast.AST) -> None:
        if isinstance(node, _FUNCS):
            self.other[node.name] += 1
            self._params(node)
        elif isinstance(node, ast.Lambda):
            self._params(node)
        elif isinstance(node, ast.ClassDef):  # a decorator can rebind the name to anything
            self.other[node.name] += 1
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            self.other[node.id] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                self.other[(alias.asname or alias.name).split(".")[0]] += 1
        elif isinstance(node, ast.MatchAs):  # ``case entry:`` binds whatever was matched
            self.other[node.name or ""] += 1

    def _params(self, fn: ast.AST) -> None:
        """Only a plain positional parameter of a ``def`` (no default) can be trusted."""
        args = fn.args  # type: ignore[attr-defined]
        positional = [*args.posonlyargs, *args.args]
        plain = len(positional) - len(args.defaults) if isinstance(fn, _FUNCS) else 0
        for index, arg in enumerate(positional):
            (self.good if index < plain else self.bad).add(arg.arg)
        for other in (*args.kwonlyargs, args.vararg):  # ``**kw`` is a dict, never ``sys``
            if other is not None:
                self.bad.add(other.arg)


def _gives_up(name: ast.Name, facts: _Facts) -> bool:
    """Whether a use of a ``sys``-carrying name reaches ``sys`` in a way that is not followed."""
    attr = facts.parents.get(name)
    if not (isinstance(attr, ast.Attribute) and attr.value is name):
        return True  # a bare sys: handed on, returned, stored, put in a container ...
    if not isinstance(attr.ctx, ast.Load) or attr.attr in _RISKY_ATTRS:
        return True
    holder = facts.parents.get(attr)
    if attr.attr == "path":  # a stored or passed ``sys.path`` can be used under another name
        return not (isinstance(holder, (ast.Attribute, ast.Subscript)) and holder.value is attr)
    if isinstance(holder, ast.keyword):
        holder = facts.parents.get(holder)
    elif isinstance(holder, ast.Starred):
        holder = facts.parents.get(holder)
    if isinstance(holder, ast.Call) and holder.func is not attr:
        return True  # handed to a call: ``getmodule(sys.exit)`` returns the module
    return False


def _reaches_sys(tree: ast.Module, facts: _Facts, sys_names: set[str]) -> bool:
    """Whether the file reaches ``sys`` in a way that is not just reading ``sys.<attr>``."""
    carriers = set(sys_names) | {"sys"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr in ("sys", "getmodule"):
            return True  # ``os.sys``, ``inspect.getmodule``
        if isinstance(node, ast.ImportFrom) and any(
            a.name in ("sys", "getmodule", "*") for a in node.names
        ):
            return True  # a star import can bind any name
        if isinstance(node, ast.Call) and _is_getattr_of_sys(node):
            return True
        if (
            isinstance(node, ast.Name)
            and node.id in carriers
            and isinstance(node.ctx, ast.Load)
            and _gives_up(node, facts)
        ):
            return True
    return False


def _is_getattr_of_sys(call: ast.Call) -> bool:
    """``getattr(os, 'sys')``, also ``getattr(os, *['sys'])``: a literal ``'sys'`` argument."""
    if not (isinstance(call.func, ast.Name) and call.func.id == "getattr"):
        return False
    nodes = (v for arg in call.args for v in ast.walk(arg))
    return any(isinstance(v, ast.Constant) and v.value == "sys" for v in nodes)


def trusted_receivers(tree: ast.Module, sys_names: set[str]) -> frozenset[str]:
    """Parameter names whose ``.path`` is an ordinary attribute; empty when not provable."""
    facts = _Facts(tree)
    if _reaches_sys(tree, facts, sys_names):
        return frozenset()
    candidates = {n for n in facts.good if n not in facts.bad and not facts.other[n]}
    return frozenset(candidates)

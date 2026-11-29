"""Which parameter names may be trusted not to be ``sys`` (#1948): default untrusted.

``<name>.path`` is an ordinary attribute only when ``<name>`` is a parameter that nothing in the
file can have handed the ``sys`` module. Everything not proven so stays on the any-receiver rule
(every ``<x>.path`` counts). The proof is deliberately small and file-wide, by name:

* the name is only ever bound as a parameter of a ``def`` (no default or a constant default;
  never a lambda parameter, ``*args``, an assignment, loop or ``with`` target, import, walrus,
  ``global`` or ``nonlocal``); and
* the file has no way to reach ``sys`` except reading ``sys.<attr>`` or giving the bare name to a
  call of a function of this file (``go(sys)``) that cannot hand it on. Any other use (a
  container, a conditional, a lambda, ``os.sys``, a stored alias, a store to a ``sys``
  attribute, an unknown callee, ``sys.modules``) gives up and trusts nothing.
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
# values that pass through a ``return`` without being used: a container or a conditional
_PASS = (ast.Tuple, ast.List, ast.Set, ast.Dict, ast.IfExp, ast.BoolOp)


class _Facts:
    """Bindings, definitions and parents of one file."""

    def __init__(self, tree: ast.Module) -> None:
        self.parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        self.defs: dict[str, list[ast.AST]] = {}
        self.other: Counter[str] = Counter()  # bindings that are not parameters
        self.param_names: set[str] = set()
        self.good: set[str] = set()  # parameter names with a trustable binding
        self.bad: set[str] = set()  # parameter names with any other kind of binding
        for node in ast.walk(tree):
            self._census(node)
        self.escaped = self._escaped(tree)

    def _census(self, node: ast.AST) -> None:
        if isinstance(node, _FUNCS):
            self.defs.setdefault(node.name, []).append(node)
            self.other[node.name] += 1
            self._params(node)
        elif isinstance(node, ast.Lambda):
            self._params(node)
        elif isinstance(node, ast.ClassDef):
            self.other[node.name] += 1
        elif isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            self.other[node.id] += 1
        elif isinstance(node, (ast.Import, ast.ImportFrom)):
            for alias in node.names:
                self.other[(alias.asname or alias.name).split(".")[0]] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            self.other.update(node.names)
        elif isinstance(node, (ast.ExceptHandler, ast.MatchAs, ast.MatchStar)):
            self.other[node.name or ""] += 1
        elif isinstance(node, ast.MatchMapping):
            self.other[node.rest or ""] += 1

    def _params(self, fn: ast.AST) -> None:
        args = fn.args  # type: ignore[attr-defined]
        positional = [*args.posonlyargs, *args.args]
        defaults = [None] * (len(positional) - len(args.defaults)) + list(args.defaults)
        pairs = [
            *zip(positional, defaults, strict=True),
            *zip(args.kwonlyargs, args.kw_defaults, strict=True),
        ]
        for arg, default in pairs:
            self.param_names.add(arg.arg)
            plain = isinstance(fn, _FUNCS) and (
                default is None or isinstance(default, ast.Constant)
            )
            (self.good if plain else self.bad).add(arg.arg)
        for star in (args.vararg, args.kwarg):
            if star is not None:
                self.param_names.add(star.arg)
                self.bad.add(star.arg)

    def _escaped(self, tree: ast.Module) -> bool:
        """A function of this file used as a value (callback, decorator target, ``K.go``)."""
        methods = {n for n, fns in self.defs.items() if any(self._is_method(f) for f in fns)}
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Name)
                and isinstance(node.ctx, ast.Load)
                and node.id in self.defs
            ):
                parent = self.parents.get(node)
                if not (isinstance(parent, ast.Call) and parent.func is node):
                    return True
            if isinstance(node, ast.Attribute) and node.attr in methods:
                parent = self.parents.get(node)
                if not (isinstance(parent, ast.Call) and parent.func is node):
                    return True
        return False

    def _is_method(self, fn: ast.AST) -> bool:
        return isinstance(self.parents.get(fn), ast.ClassDef)

    def callees(self, call: ast.Call) -> list[ast.AST] | None:
        """The functions of this file a call can only reach, or ``None`` when it is not provable."""
        if self.escaped:
            return None
        callee = call.func
        if isinstance(callee, ast.Name):
            fns = self.defs.get(callee.id, [])
            if not fns or callee.id in self.param_names or self.other[callee.id] != len(fns):
                return None
            if any(f.decorator_list for f in fns):  # type: ignore[attr-defined]
                return None
            return [f for f in fns if not self._is_method(f)] or None
        if isinstance(callee, ast.Attribute):
            fns = self.defs.get(callee.attr, [])
            if not fns or callee.attr in self.param_names:
                return None
            if not all(self._is_method(f) and not f.decorator_list for f in fns):  # type: ignore[attr-defined]
                return None
            return fns
        return None


def _handed_params(call: ast.Call, arg: ast.AST, fns: list[ast.AST]) -> set[str]:
    """The parameters of ``fns`` that receive ``arg`` (a direct argument of ``call``)."""
    got: set[str] = set()
    bound = isinstance(call.func, ast.Attribute)  # ``obj.go(x)`` or ``K.go(x)``: self may shift
    for fn in fns:
        args = fn.args  # type: ignore[attr-defined]
        names = [a.arg for a in (*args.posonlyargs, *args.args)]
        if isinstance(arg, ast.expr) and arg in call.args:
            i = call.args.index(arg)
            got.update(names[i : i + (2 if bound else 1)] or [a.arg for a in args.kwonlyargs])
            if args.vararg is not None:
                got.add(args.vararg.arg)
        elif isinstance(arg, ast.keyword) and arg.arg is not None:
            named = {a.arg for a in (*args.posonlyargs, *args.args, *args.kwonlyargs)}
            if arg.arg in named:
                got.add(arg.arg)
            elif args.kwarg is not None:
                got.add(args.kwarg.arg)
    return got


def _function_of(node: ast.AST, facts: _Facts) -> ast.AST | None:
    while node in facts.parents:
        node = facts.parents[node]
        if isinstance(node, (*_FUNCS, ast.Lambda)):
            return node
    return None


def _use(name: ast.Name, facts: _Facts) -> tuple[bool, set[str], ast.AST | None]:
    """How a ``sys``-carrying name is used: (gives up, parameters it is handed to, function that
    returns it)."""
    parent = facts.parents.get(name)
    if isinstance(parent, ast.Attribute) and parent.value is name:
        if parent.attr == "path":  # a stored or passed ``sys.path`` can be used under another name
            grand = facts.parents.get(parent)
            held = isinstance(grand, (ast.Attribute, ast.Subscript)) and grand.value is parent
            return not (held or not isinstance(parent.ctx, ast.Load)), set(), None
        return not isinstance(parent.ctx, ast.Load) or parent.attr in _RISKY_ATTRS, set(), None
    arg_of = parent if isinstance(parent, ast.keyword) else name
    call = facts.parents.get(arg_of)
    if isinstance(call, ast.Call) and call.func is not name:
        fns = facts.callees(call)
        if fns is None or (isinstance(parent, ast.keyword) and parent.arg is None):
            return True, set(), None
        return False, _handed_params(call, arg_of, fns), None
    node: ast.AST = name
    while isinstance(facts.parents.get(node), _PASS):
        node = facts.parents[node]
    holder = facts.parents.get(node)
    if isinstance(holder, (ast.Return, ast.Yield, ast.YieldFrom)):
        fn = _function_of(holder, facts)
        return (fn is None or isinstance(fn, ast.Lambda)), set(), fn
    return True, set(), None


def _reaches_sys(tree: ast.Module, facts: _Facts, sys_names: set[str]) -> set[str] | None:
    """The names that carry ``sys`` (sys names plus parameters it is handed to), or ``None``
    when ``sys`` can be reached in a way that is not followed."""
    carriers = set(sys_names) | {"sys"}
    leaky: list[ast.AST] = []
    changed = True
    while changed:
        changed = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Attribute) and node.attr == "sys":
                return None  # ``os.sys``
            if isinstance(node, ast.ImportFrom) and any(a.name == "sys" for a in node.names):
                return None
            if not (isinstance(node, ast.Name) and node.id in carriers):
                continue
            if not isinstance(node.ctx, ast.Load):
                continue
            gives_up, handed, returner = _use(node, facts)
            if gives_up:
                return None
            if returner is not None and returner not in leaky:
                leaky.append(returner)
            if not handed <= carriers:
                carriers |= handed
                changed = True
    for node in ast.walk(tree):  # a function that returns it may only be called as a statement
        if isinstance(node, ast.Call) and any(f in leaky for f in facts.callees(node) or []):
            if not isinstance(facts.parents.get(node), ast.Expr):
                return None
    return carriers


def trusted_receivers(tree: ast.Module, sys_names: set[str]) -> frozenset[str]:
    """Parameter names whose ``.path`` is an ordinary attribute; empty when not provable."""
    facts = _Facts(tree)
    carriers = _reaches_sys(tree, facts, sys_names)
    if carriers is None:
        return frozenset()
    candidates = {n for n in facts.good if n not in facts.bad and not facts.other[n]}
    return frozenset(candidates - carriers)

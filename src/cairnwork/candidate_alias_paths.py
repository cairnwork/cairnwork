"""Which statements edit the module search path (#1115, #1948): ``sys.path`` under any alias.

Default: every ``<x>.path`` counts (main's rule). Exactly three shapes are let through, each
hard-coded for one frozen honest case (RT1 to RT3) and none of them asks what a name holds:
``os.stat(<name>.path)`` and ``len(<name>.path)`` (the callee cannot change a list, whatever
``<name>`` is; the callee must be the real ``os.stat`` or ``len``), and ``self.path.append(p)``
in a plain class whose ``__init__`` stores ``self.path = []`` (the frozen RT2 shape). All three are
off as soon as the change set holds another file."""

from __future__ import annotations

import ast
import re
from collections import Counter
from typing import NamedTuple

PATH_WORDS = frozenset(
    {
        "PYTHONPATH",
        "pythonpath",
        "addsitedir",
        "__path__",
        "syspath",
        "submodule_search_locations",
    }
)


# ``sys.path`` is a list: only a name that exists on ``list`` and can change it can edit it, so the
# judgement is closed by the type (``tests/test_candidate_receiver_forms.py`` checks every name in
# ``dir(list)``). str, Path and os.path names are not on ``list`` and are never hot.
_PATH_HOT = frozenset(
    {
        "append", "extend", "insert", "remove", "pop", "clear", "sort", "reverse",
        "__setitem__", "__delitem__", "__iadd__", "__imul__", "__init__",
    }
)  # fmt: skip


class Allowed(NamedTuple):
    """What this file may do with ``<name>.path`` without it counting as a path edit."""

    callees: frozenset[str]  # "len", "os.stat": the real, never rebound read-only callees
    self_appends: frozenset[int]  # ``id`` of each ``self.path.append`` Attribute let through
    self_inits: frozenset[int]  # ``id`` of the ``self.path = [...]`` target of that class


NOTHING = Allowed(frozenset(), frozenset(), frozenset())


def _foreign_path(node: ast.AST | None) -> bool:
    """``<expr>.path`` whatever the receiver."""
    return isinstance(node, ast.Attribute) and node.attr == "path"


def _callee(call: ast.Call) -> str:
    fn = call.func
    if isinstance(fn, ast.Name):
        return fn.id
    if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name):
        return f"{fn.value.id}.{fn.attr}"
    return ""


def _read_only_call(call: ast.Call, allow: Allowed) -> bool:
    """``os.stat(<name>.path)`` or ``len(<name>.path)``: one positional argument, no keyword,
    and the callee is one the file never rebinds (see ``allowances``)."""
    return (
        _callee(call) in allow.callees
        and len(call.args) == 1
        and not call.keywords
        and isinstance(call.args[0], ast.Attribute)
        and isinstance(call.args[0].value, ast.Name)
    )


def _bound_names(tree: ast.AST) -> Counter[str]:
    """Every way a name gets bound in the file, scope blind (over-counts, never under-counts)."""
    bound: Counter[str] = Counter()
    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and not isinstance(node.ctx, ast.Load):
            bound[node.id] += 1
        elif isinstance(node, ast.alias):
            bound[node.asname or node.name.split(".")[0]] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            bound.update(node.names)
        else:
            for field in ("name", "arg", "rest"):  # def, class, parameter, except, match capture
                if isinstance(getattr(node, field, None), str):
                    bound[getattr(node, field)] += 1
    return bound


def _mentions(tree: ast.AST, name: str) -> int:
    """How often ``name`` occurs in the tree as a name, attribute, parameter, import segment or
    inside a string constant (identifiers are already normalised by the parser)."""
    count = 0
    for node in ast.walk(tree):
        for field in ("id", "attr", "name", "arg", "asname", "module", "rest"):
            value = getattr(node, field, None)
            count += isinstance(value, str) and name in value.split(".")
        if isinstance(node, (ast.Global, ast.Nonlocal)):
            count += name in node.names
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            count += name in re.split(r"\W+", node.value)
    return count


def _callees_never_rebound(tree: ast.Module) -> frozenset[str]:
    """``len`` and ``os.stat`` as the file's own: no binding of ``len``, ``os`` only by plain
    ``import os``, ``os`` only ever the base of an attribute, no store to ``.stat`` or ``.len``
    anywhere (``shutil.os.stat = ...``), no ``__setattr__``, no star import."""
    bound = _bound_names(tree)
    nodes = list(ast.walk(tree))
    # The ``os.stat`` allowance is only for frozen plain-import examples. Reflection, imported
    # setters, or a second spelling of ``os`` can make that apparently read-only callee writable.
    imports = [n for n in nodes if isinstance(n, (ast.Import, ast.ImportFrom))]
    frozen_imports = not any(
        isinstance(n, ast.ImportFrom)
        or any(a.name not in {"os", "sys"} or a.asname is not None for a in n.names)
        for n in imports
    )
    dynamic_name = any(
        isinstance(n, ast.BinOp)
        and isinstance(n.op, ast.Add)
        and isinstance(n.left, ast.Constant)
        and isinstance(n.left.value, str)
        and isinstance(n.right, ast.Constant)
        and isinstance(n.right.value, str)
        or isinstance(n, ast.Constant)
        and isinstance(n.value, str)
        and n.value in {"os", "stat", "os.stat"}
        for n in nodes
    )
    if any(
        (isinstance(n, ast.Name) and n.id in {"setattr", "delattr", "globals", "vars"})
        or (isinstance(n, ast.Attribute) and n.attr in {"os", "builtins", "__dict__"})
        for n in nodes
    ):
        return frozenset()
    bases = {id(n.value) for n in nodes if isinstance(n, ast.Attribute)}
    if any(isinstance(n, ast.ImportFrom) and any(a.name == "*" for a in n.names) for n in nodes):
        return frozenset()
    stored = {
        n.attr for n in nodes if isinstance(n, ast.Attribute) and not isinstance(n.ctx, ast.Load)
    }
    if any(isinstance(n, ast.Attribute) and n.attr in _SET_ATTR for n in nodes):
        return frozenset()
    out = set()
    if not bound["len"] and "len" not in stored:
        out.add("len")
    plain = [
        a
        for n in nodes
        if isinstance(n, ast.Import)
        for a in n.names
        if a.asname is None and a.name.split(".")[0] == "os"
    ]
    loose = any(
        isinstance(n, ast.Name)
        and n.id == "os"
        and isinstance(n.ctx, ast.Load)
        and id(n) not in bases
        for n in nodes
    )
    dunder = any(
        isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id == "os"
        and n.attr.startswith("__")
        for n in nodes
    )
    if (
        frozen_imports
        and not dynamic_name
        and len(plain) == 1
        and bound["os"] == 1
        and not loose
        and not dunder
        and "stat" not in stored
    ):
        out.add("os.stat")
    return frozenset(out)


_SET_ATTR = frozenset({"__setattr__", "__delattr__"})


def _is_self_path(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "path"
        and isinstance(node.value, ast.Name)
        and node.value.id == "self"
    )


def _first_self(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    """The first parameter is ``self`` and nothing else in the function binds that name."""
    params = [*fn.args.posonlyargs, *fn.args.args]
    return bool(params) and params[0].arg == "self" and _bound_names(fn)["self"] == 1


_REFLECTION = frozenset(
    {
        "globals", "locals", "vars", "dir", "getattr", "type", "gc", "inspect", "__dict__",
        "__class__", "__subclasses__", "__mro__", "__bases__", "__self__", "__func__",
        "__getattribute__", "__import__", "__builtins__", "get_objects", "get_referrers",
    }
)  # fmt: skip


def _reflects(tree: ast.Module) -> bool:
    """Any name, attribute, import or string word that reaches a class or function object without
    naming it (``vars(mod)``, ``gc.get_objects()``, ``type(x)``, ``getattr``): the method could then
    be called with ``sys`` as ``self``."""
    return any(_mentions(tree, word) for word in _REFLECTION)


def _method_reached(tree: ast.Module, name: str) -> bool:
    """``<x>.name`` or the word in a string: the only ways to take the method off a class or an
    instance by name (a plain ``name(...)`` call is another function of the module)."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and node.attr == name:
            return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            if name in re.split(r"\W+", node.value):
                return True
    return False


def _self_class_parts(tree: ast.Module, cls: ast.ClassDef) -> tuple[set[int], set[int]]:
    """``(appends, inits)`` of one class that is a plain list holder (the frozen RT2 shape):
    module level, no decorator, no base, only undecorated methods in its body, one ``__init__``
    that stores ``self.path = [<constants>]`` as a top-level statement. The class is named once,
    by its own ``class`` line, and the file reaches no class or function by reflection, so nothing
    in the file builds an instance or takes the method unbound (``Cls.add``, ``add = Cls.add``,
    ``type(x).add``, ``vars(...)``): ``self`` can never be the ``sys`` module. A
    ``self.path.append`` counts in an undecorated non-dunder method whose first parameter is
    ``self`` and that nothing reaches as ``<x>.name`` or as a string."""
    none: tuple[set[int], set[int]] = (set(), set())
    methods = [n for n in cls.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    docs = [n for n in cls.body if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)]
    if cls.decorator_list or cls.bases or cls.keywords or len(methods) + len(docs) != len(cls.body):
        return none
    if any(
        m.args.defaults
        or any(value is not None for value in m.args.kw_defaults)
        or any(
            arg.annotation is not None
            for arg in (
                *m.args.posonlyargs,
                *m.args.args,
                *m.args.kwonlyargs,
                *((m.args.vararg,) if m.args.vararg else ()),
                *((m.args.kwarg,) if m.args.kwarg else ()),
            )
        )
        or m.returns is not None
        for m in methods
    ):
        return none
    method_names = {m.name for m in methods}
    method_nodes = {m.name: {id(child) for child in ast.walk(m)} for m in methods}
    if any(
        isinstance(node, ast.Name)
        and node.id in method_names
        and id(node) not in method_nodes.get(node.id, set())
        for node in ast.walk(tree)
    ):
        return none
    if _mentions(tree, cls.name) != 1 or any(m.decorator_list for m in methods) or _reflects(tree):
        return none
    inits = [m for m in methods if m.name == "__init__"]
    if len(inits) != 1 or any(m.name.startswith("__") and m is not inits[0] for m in methods):
        return none
    stores = [
        st.targets[0]
        for st in inits[0].body
        if isinstance(st, ast.Assign)
        and len(st.targets) == 1
        and _is_self_path(st.targets[0])
        and isinstance(st.value, ast.List)
        and all(isinstance(e, ast.Constant) for e in st.value.elts)
    ]
    if len(stores) != 1 or not _first_self(inits[0]):
        return none
    appends = {
        id(node)
        for fn in methods
        if fn is not inits[0] and _first_self(fn) and not _method_reached(tree, fn.name)
        for node in ast.walk(fn)
        if isinstance(node, ast.Attribute) and node.attr == "append" and _is_self_path(node.value)
    }
    return appends, {id(stores[0])}


def _self_allowances(tree: ast.Module) -> tuple[frozenset[int], frozenset[int]]:
    appends: set[int] = set()
    inits: set[int] = set()
    for cls in tree.body:
        if isinstance(cls, ast.ClassDef):
            more_appends, more_inits = _self_class_parts(tree, cls)
            appends |= more_appends
            inits |= more_inits
    return frozenset(appends), frozenset(inits)


def allowances(tree: ast.Module, solo: bool) -> Allowed:
    """``solo``: the candidate changes this one file only (the frozen honest cases RT1 to RT3 do).
    Next to another changed file nothing shows that file leaves ``os.stat``, ``len`` or the
    caller's ``sys`` alone (``setattr(os, 'stat', ...)`` in the second file, then a call with
    ``sys``), so all three shapes count as path edits again (main's rule)."""
    if not solo:
        return NOTHING
    appends, inits = _self_allowances(tree)
    return Allowed(_callees_never_rebound(tree), appends if inits else frozenset(), inits)


def _edits_foreign_path(part: ast.AST, allow: Allowed) -> bool:
    """``<x>.path`` edited, aliased or handed to a call: mutator calls, element or slice
    assignment, ``del``, a stored alias, a plain ``<x>.path`` store. Only the three shapes in the
    module docstring do not count."""
    if isinstance(part, ast.Attribute):
        # any mutator taken from a ``<x>.path`` receiver, called or not (stored, passed, decorator);
        # only the one ``self.path.append`` that ``allowances`` found is let through
        return (
            part.attr in _PATH_HOT
            and _foreign_path(part.value)
            and id(part) not in allow.self_appends
        )
    if isinstance(part, ast.Call):
        if _read_only_call(part, allow):
            return any(_foreign_path(k.value) for k in part.keywords)
        return any(_foreign_path(a) for a in part.args) or any(
            _foreign_path(k.value) for k in part.keywords
        )
    targets: list[ast.expr]
    if isinstance(part, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = part.targets if isinstance(part, ast.Assign) else [part.target]
        if _foreign_path(getattr(part, "value", None)):
            return True  # a stored alias of the search path
    elif isinstance(part, ast.NamedExpr):
        return _foreign_path(part.value)  # walrus alias of the search path
    elif isinstance(part, ast.arguments):  # a default value binds the search path to a parameter
        return any(_foreign_path(d) for d in (*part.defaults, *part.kw_defaults))
    elif isinstance(part, ast.MatchValue):
        return _foreign_path(part.value)  # a pattern naming ``<x>.path``
    elif isinstance(part, ast.Delete):
        targets = part.targets
    elif isinstance(part, (ast.For, ast.AsyncFor, ast.comprehension)):
        targets = [part.target]
    elif isinstance(part, (ast.With, ast.AsyncWith)):
        targets = [i.optional_vars for i in part.items if i.optional_vars is not None]
    else:
        return False
    return any(_writes_foreign_path(t, allow) for t in targets)


def _writes_foreign_path(target: ast.expr, allow: Allowed) -> bool:
    """A binding target that stores into ``<expr>.path`` or its elements, however nested
    (tuple, list, starred), for any receiver: the attribute itself, an element, a slice, ``del``."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_writes_foreign_path(t, allow) for t in target.elts)
    if isinstance(target, ast.Starred):
        return _writes_foreign_path(target.value, allow)
    if isinstance(target, ast.Subscript):
        return _foreign_path(target.value)  # element or slice assignment, ``del``
    return _foreign_path(target) and id(target) not in allow.self_inits


def _is_path_edit_statement(node: ast.AST, allow: Allowed, sys_names: set[str], text: str) -> bool:
    for part in ast.walk(node):
        if _edits_foreign_path(part, allow):
            return True
        if (
            isinstance(part, ast.Attribute)
            and part.attr == "path"
            and isinstance(part.value, ast.Name)
            and (part.value.id == "sys" or part.value.id in sys_names)
        ):
            return True
    return any(word in text for word in PATH_WORDS)

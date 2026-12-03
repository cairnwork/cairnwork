"""Bare ``import inspect`` / ``import types`` that only read a few plain attributes (#1966).

Both modules are in ``IMPORT_MODULES``, so any import of them is judged to change sys.path. That
is too coarse for code that only takes ``inspect.signature`` or ``types.SimpleNamespace``.
``benign_imports`` returns the ids of the ``Import`` nodes that may be left out of that rule. It
stays narrow and fails closed: the statement sits in a function body (never at module or class
level, where the name becomes a global or class attribute others can reach) and is a single
``import inspect`` or ``import types``
(no ``as``, no dotted name, no second name), the name is bound nowhere else in the file (no
second import, parameter, assignment, ``del``, ``def``, ``global`` ...), and every use of the
name anywhere in the file is a read of one of the ``SAFE_ATTRS`` attributes; when that attribute
is called, an ``inspect`` one takes exactly one positional argument and at most
``follow_wrapped``, no spread (``eval_str=True`` would run annotation strings), a ``types``
one no spread. A
``from_callable`` attribute or ``eval_str`` keyword anywhere, or ``inspect.signature`` read
without being called (``sig = inspect.signature``), keeps the import flagged. A bare use
(``f(inspect)``, ``m = inspect``), any other attribute, a store or delete keeps the import
flagged, and so do ``from inspect import ...``, ``import inspect.x`` and ``import types, site``.
"""

from __future__ import annotations

import ast

SAFE_ATTRS: dict[str, frozenset[str]] = {
    "inspect": frozenset(
        {
            "signature",  # Signature inspection is the intended narrow read.
            "isclass",  # Type predicates do not expose import state.
            "isfunction",  # Function predicates do not expose import state.
            "ismethod",  # Method predicates do not expose import state.
            "iscoroutinefunction",  # Coroutine predicates do not expose import state.
            "Parameter",  # Parameter metadata construction is the intended narrow read.
            "getdoc",  # Documentation lookup is the intended narrow read.
            "cleandoc",  # Documentation cleanup is the intended narrow read.
        }
    ),
    "types": frozenset(
        {
            "SimpleNamespace",  # Lightweight namespace construction is the intended narrow read.
            "MethodType",  # Method wrapper construction is the intended narrow read.
            "GeneratorType",  # The generator type constant is metadata.
            "NoneType",  # The None type constant is metadata.
            "GenericAlias",  # Generic alias construction is the intended narrow read.
            "MappingProxyType",  # Read-only mapping wrapper construction is a narrow read.
        }
    ),
}  # fmt: skip


def is_import_module(dotted: str, modules: frozenset[str]) -> bool:
    return any(dotted == m or dotted.startswith(m + ".") for m in modules)


def _plain_call(call: ast.Call) -> bool:
    """A call that cannot make the callee run code it was handed: ``inspect`` functions take
    exactly one positional argument and at most ``follow_wrapped`` (``eval_str=True`` evaluates
    annotation strings, ``globals``/``locals`` feed that); ``types`` calls only may not spread
    arguments."""
    if any(isinstance(a, ast.Starred) for a in call.args) or any(
        k.arg is None for k in call.keywords
    ):
        return False
    func = call.func
    if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
        if func.value.id == "inspect":
            names = {k.arg for k in call.keywords}
            return len(call.args) == 1 and names <= {"follow_wrapped"}
    return True


_RESULT_READS = frozenset({"parameters", "return_annotation"})


def _misused_results(nodes: list[ast.AST]) -> set[int]:
    """ids of ``inspect.signature(...)``/``inspect.Signature(...)`` calls whose result is used for
    more than a plain read: a method on it (``.replace(parameters=...)``, ``.bind``) may run code
    handed in, and a result that is bound, returned or passed on can reach ``from_callable`` by
    name (match patterns, ``__match_args__``). Allowed only: ``.parameters`` and
    ``.return_annotation`` read directly."""
    made = {
        id(n): id(n.func)
        for n in nodes
        if isinstance(n, ast.Call)
        and isinstance(n.func, ast.Attribute)
        and isinstance(n.func.value, ast.Name)
        and n.func.value.id == "inspect"
        and n.func.attr in {"signature", "Signature"}
    }
    bad: set[int] = set()
    for p in nodes:
        for c in ast.iter_child_nodes(p):
            if id(c) not in made:
                continue
            if not (isinstance(p, ast.Attribute) and p.attr in _RESULT_READS):
                bad.add(made[id(c)])
    return bad


def _evaluates(node: ast.AST) -> bool:
    """``from_callable`` or an ``eval_str`` keyword anywhere: annotation strings may be run."""
    if isinstance(node, ast.Attribute):
        return node.attr == "from_callable"
    return isinstance(node, ast.keyword) and node.arg == "eval_str"


def _function_imports(root: ast.AST) -> set[int]:
    """ids of ``Import`` nodes whose nearest enclosing scope is a function body. Such a name is a
    local: it never becomes a module global that ``from module import *`` could carry out, nor
    a class attribute (``C.inspect``). A module-level or class-level import is never exempt."""
    found: set[int] = set()
    stack: list[tuple[ast.AST, bool]] = [(root, False)]
    while stack:
        node, in_func = stack.pop()
        if isinstance(node, ast.Import) and in_func:
            found.add(id(node))
        if isinstance(node, ast.ClassDef):
            in_func = False
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            in_func = True
        stack.extend((child, in_func) for child in ast.iter_child_nodes(node))
    return found


def _module_imports(root: ast.AST) -> set[int]:
    """ids of imports in module scope, excluding class and function bodies."""
    found: set[int] = set()
    stack: list[tuple[ast.AST, bool]] = [(root, False)]
    while stack:
        node, nested = stack.pop()
        if isinstance(node, ast.Import) and not nested:
            found.add(id(node))
        nested |= isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef))
        stack.extend((child, nested) for child in ast.iter_child_nodes(node))
    return found


def benign_imports(tree: ast.AST, *, module_level_ok: bool = False) -> set[int]:
    """ids of the bare ``import inspect`` / ``import types`` nodes that only read SAFE_ATTRS."""
    nodes = list(ast.walk(tree))  # iterative: a deeply nested source cannot recurse
    in_function = _function_imports(tree)
    in_module = _module_imports(tree) if module_level_ok else set()
    candidates = {
        a.name: id(n)
        for n in nodes
        if isinstance(n, ast.Import) and len(n.names) == 1
        for a in n.names
        if a.asname is None
        and a.name in SAFE_ATTRS
        and (id(n) in in_function or id(n) in in_module)
    }
    bad: set[str] = set()
    ok_loads: set[int] = set()  # Name loads that are the receiver of a safe attribute read
    bad_calls = {id(n.func) for n in nodes if isinstance(n, ast.Call) and not _plain_call(n)}
    bad_calls |= _misused_results(nodes)
    called = {id(n.func) for n in nodes if isinstance(n, ast.Call)}
    if any(_evaluates(n) for n in nodes):
        return set()
    for n in nodes:
        if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            if id(n) in bad_calls or (n.attr == "signature" and id(n) not in called):
                continue  # ``sig = inspect.signature`` could be called with eval_str later
            if isinstance(n.ctx, ast.Load) and n.attr in SAFE_ATTRS.get(n.value.id, ()):
                ok_loads.add(id(n.value))
    bindings: dict[str, int] = {}
    for n in nodes:
        if isinstance(n, ast.Name):
            if id(n) not in ok_loads:
                bad.add(n.id)
        elif isinstance(n, ast.alias):
            name = (n.asname or n.name).partition(".")[0]
            bindings[name] = bindings.get(name, 0) + 1
        elif isinstance(n, ast.arg):
            bad.add(n.arg)
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            bad.add(n.name)
        elif isinstance(n, (ast.Global, ast.Nonlocal)):
            bad.update(n.names)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bad.add(n.name)
        elif isinstance(n, (ast.MatchAs, ast.MatchStar)) and n.name:
            bad.add(n.name)
        elif isinstance(n, ast.MatchMapping) and n.rest:
            bad.add(n.rest)
    return {i for name, i in candidates.items() if name not in bad and bindings.get(name) == 1}

"""Identifier rules for the doctest launch gate (#2044, replaces the #2048 enumeration).

Earlier rounds listed the ways a ``pytest_*`` hook name can be bound (def, assign, import alias,
walrus, match capture, module ``__getattr__`` ...) and each review found the next form. These rules
do not look at the binding form. ``identifiers`` yields EVERY identifier of an AST: each ``str``
or list-of-``str`` field of every node that is not a ``Constant`` (``type_comment`` and ``kind``
aside), NFKC-normalized, a dotted import name split on ``.``. A new syntax still has to write the
name, so it still shows up. The rules read those identifiers together with the node that holds
them, for every ``.py`` file of the tree:

T1  A dunder identifier is allowed only as a load of ``__name__`` and the like (``_LOAD_OK``), as
    ``super().__x__``, as ``from __future__``, as a ``def`` or assignment target directly in a
    class body, or as a store of ``__all__``, ``__version__``, ``__author__`` or ``__test__`` at
    module level (``__tracebackhide__`` anywhere). A module-level ``__getattr__`` or ``__dir__``
    in any form therefore fails, because module level is not a class body.
T2  No ``pytest_`` identifier (start-up code such as conftest.py is refused before these rules
    run, candidate_doctest_signal.py rule 3).
T3  No identifier that holds ``doctest``. T4 No ``_pytest*`` or ``pluggy`` name.
T5  No ``globals()``/``vars()``/``locals()`` written by subscript or reached by ``.get`` and the
    like, and no string key (subscript, ``.get``-style or ``getattr``-style) that starts with
    ``pytest_`` or holds ``doctest``. ``super().__x__`` (T1) is only the zero-argument form, only
    when ``super`` is never rebound in the file, and never ``__getattribute__``, ``__getattr__``,
    ``__dict__``, ``__globals__`` or ``__setattr__``.

Capability ceiling: a library state change made by an ordinary method call that names nothing
above (``codecs.register``, ``warnings.filterwarnings``); installed plugins, ``PYTEST_ADDOPTS``
and other environment; code written to disk at run time and imported later; an object injected
through ``doctest_namespace``. False refusals: any file with a ``doctest``, ``_pytest``,
``pluggy`` or ``pytest_`` identifier or a dunder outside the list. The price is the refusal of a
stdlib-named file next to such code.
"""

from __future__ import annotations

import ast
import unicodedata
from collections.abc import Iterator

_SKIP_FIELDS = frozenset({"type_comment", "kind"})
_LOAD_OK = frozenset(
    "__name__ __qualname__ __module__ __doc__ __file__ __version__ __all__ __wrapped__ "
    "__class__".split()
)
_MODULE_STORE = frozenset("__all__ __version__ __author__ __tracebackhide__ __test__".split())
_FUNCS = (ast.FunctionDef, ast.AsyncFunctionDef)
_SCOPES = (*_FUNCS, ast.ClassDef, ast.Lambda)
_ASSIGNS = (ast.Assign, ast.AnnAssign, ast.AugAssign)
# The only dunders a zero-argument ``super()`` may reach: ordinary methods a subclass extends. An
# allowlist, not a denylist (#2113 review: ``__import__``, ``__subclasses__``, ``__builtins__``,
# ``__delattr__``, ``__code__``, ``__closure__``, ``__loader__`` and ``__spec__`` were missing).
_OK_ON_SUPER = frozenset(
    "__init__ __new__ __init_subclass__ __repr__ __str__ __eq__ __ne__ __hash__ __bool__ __len__ "
    "__iter__ __next__ __contains__ __enter__ __exit__ __call__ __lt__ __le__ __gt__ __ge__ "
    "__format__ __reduce__ __reduce_ex__ __getstate__ __setstate__ __copy__ __deepcopy__ "
    "__getitem__ __setitem__ __delitem__ __post_init__".split()
)
_NAMESPACES = frozenset({"globals", "vars", "locals"})
_KEYED = frozenset("get setdefault pop update __setitem__ __getitem__ __delitem__".split())
_KEY_FUNCS = frozenset({"getattr", "setattr", "delattr", "hasattr"})


def parents_of(tree: ast.AST) -> dict[int, ast.AST]:
    return {id(child): node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def identifiers(tree: ast.AST) -> Iterator[tuple[str, ast.AST, str]]:
    """Every identifier string of ``tree`` with the node and the field that hold it."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant):
            continue
        for field, value in ast.iter_fields(node):
            if field in _SKIP_FIELDS:
                continue
            for item in value if isinstance(value, list) else [value]:
                if isinstance(item, str):
                    for part in item.split("."):  # an import name may be dotted
                        yield unicodedata.normalize("NFKC", part), node, field


def tree_unsafe(tree: ast.AST) -> bool:
    """T1-T5 for one Python file."""
    parents = parents_of(tree)
    found = list(identifiers(tree))
    rebound = any(  # ``super`` named anywhere but as a plain load: no ``super()`` is trusted
        ident == "super" and not (isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load))
        for ident, node, _field in found
    )
    if _keyed_reach(tree):
        return True
    for ident, node, field in found:
        if len(ident) > 4 and ident.startswith("__") and ident.endswith("__"):
            if not _dunder_allowed(ident, node, field, parents, rebound):
                return True
        folded = ident.casefold()
        if "doctest" in folded or ident.startswith(("_pytest", "pytest_")) or ident == "pluggy":
            return True
    return False


def _keyed_reach(tree: ast.AST) -> bool:
    """T5: a namespace written by key, or a hook name spelled as a string key."""
    for node in ast.walk(tree):
        keys: list[ast.AST] = []
        if isinstance(node, ast.Subscript):
            if _namespace_call(node.value) and not isinstance(node.ctx, ast.Load):
                return True  # ``globals()['x'] = ...``
            keys.append(node.slice)
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Attribute) and func.attr in _KEYED:
                if _namespace_call(func.value):
                    return True  # ``vars().get(...)``, ``globals().__setitem__(...)``
                keys.extend(node.args)
            elif isinstance(func, ast.Name) and func.id in _KEY_FUNCS:
                keys.extend(node.args[1:2])
        for key in keys:
            for part in ast.walk(key):
                if isinstance(part, ast.Constant) and isinstance(part.value, str):
                    text = unicodedata.normalize("NFKC", part.value)
                    if text.startswith("pytest_") or "doctest" in text.casefold():
                        return True
    return False


def _namespace_call(node: ast.AST) -> bool:
    return (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in _NAMESPACES
    )


def _dunder_allowed(ident: str, node: ast.AST, field: str, parents: dict, rebound: bool) -> bool:
    if isinstance(node, ast.Name):
        if isinstance(node.ctx, ast.Load):
            return ident in _LOAD_OK
        return isinstance(node.ctx, ast.Store) and _store_ok(ident, node, parents)
    if isinstance(node, ast.Attribute):
        return isinstance(node.ctx, ast.Load) and (
            ident in _LOAD_OK or (not rebound and _on_super(ident, node))
        )
    if isinstance(node, ast.ImportFrom):
        return field == "module" and ident == "__future__"
    if isinstance(node, _FUNCS):
        return field == "name" and isinstance(parents.get(id(node)), ast.ClassDef)
    return False


def _on_super(ident: str, node: ast.Attribute) -> bool:
    """``super().__x__`` with no arguments, for a dunder on the ordinary-method allowlist."""
    call = node.value
    return (
        ident in _OK_ON_SUPER
        and isinstance(call, ast.Call)
        and isinstance(call.func, ast.Name)
        and call.func.id == "super"
        and not call.args
        and not call.keywords
    )


def _store_ok(ident: str, node: ast.Name, parents: dict) -> bool:
    if ident == "__tracebackhide__":
        return True
    statement = parents.get(id(node))
    if isinstance(statement, _ASSIGNS) and isinstance(parents.get(id(statement)), ast.ClassDef):
        return True  # ``__slots__ = ...`` directly in a class body
    if ident not in _MODULE_STORE:
        return False
    scope = parents.get(id(node))
    while scope is not None and not isinstance(scope, _SCOPES):
        scope = parents.get(id(scope))
    return scope is None

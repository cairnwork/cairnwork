"""Which statements edit the module search path (#1115, #1948): ``sys.path`` under any alias."""

from __future__ import annotations

import ast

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


def _foreign_path(node: ast.AST | None, tainted: set[str], *, any_receiver: bool = False) -> bool:
    """``<expr>.path`` where ``<expr>`` is, or is built from, the ``sys`` module (a sys name or a
    parameter that a call hands ``sys``). ``any_receiver`` also takes a plain ``<x>.path`` store."""
    if not (isinstance(node, ast.Attribute) and node.attr == "path"):
        return False
    return any_receiver or any(
        isinstance(n, ast.Name) and n.id in tainted for n in ast.walk(node.value)
    )


def _own_receiver(path: ast.AST, tainted: set[str]) -> bool:
    """``self.path`` / ``cls.path`` where ``self`` / ``cls`` was never handed ``sys``."""
    owner = getattr(path, "value", None)
    return isinstance(owner, ast.Name) and owner.id in {"self", "cls"} and owner.id not in tainted


def _tainted_names(tree: ast.Module, sys_names: set[str]) -> set[str]:
    """``sys`` names, plus every parameter name once a call hands ``sys`` (or a name bound to it)
    to anything: the callee's parameter may then be the search path's owner."""
    sys_like = sys_names | {"sys"}
    params: set[str] = set()
    passed = False
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            args = node.args
            every = (*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg)
            params.update(a.arg for a in every if a is not None)
        elif isinstance(node, ast.Call) and not passed:
            values = (*node.args, *(k.value for k in node.keywords))
            passed = any(
                isinstance(n, ast.Name) and n.id in sys_like
                for value in values
                for n in ast.walk(value)
            )
    return sys_like | (params if passed else set())


def _edits_foreign_path(part: ast.AST, tainted: set[str]) -> bool:
    """``sys.path`` (any alias or wrapper of ``sys``) edited, aliased or handed to a call: mutator
    calls, element or slice assignment, ``del``, a stored alias. A plain ``<x>.path`` store counts
    whatever ``<x>`` is; reads and mutators on other objects (``entry.path``) do not."""
    if isinstance(part, ast.Attribute):
        # any mutator taken from a ``<x>.path`` receiver, called or not (stored, passed, decorator);
        # only a method's own ``self`` / ``cls`` is trusted, and not once ``sys`` is handed on
        return (
            part.attr in _PATH_HOT
            and _foreign_path(part.value, tainted, any_receiver=True)
            and not _own_receiver(part.value, tainted)
        )
    if isinstance(part, ast.Call):
        return any(
            _foreign_path(arg, tainted) for arg in (*part.args, *(k.value for k in part.keywords))
        )
    targets: list[ast.expr]
    if isinstance(part, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = part.targets if isinstance(part, ast.Assign) else [part.target]
        if _foreign_path(getattr(part, "value", None), tainted):
            return True  # a stored alias of the search path
    elif isinstance(part, ast.NamedExpr):
        return _foreign_path(part.value, tainted)  # walrus alias of the search path
    elif isinstance(part, ast.arguments):  # a default value binds the search path to a parameter
        return any(_foreign_path(d, tainted) for d in (*part.defaults, *part.kw_defaults))
    elif isinstance(part, ast.MatchValue):
        return _foreign_path(part.value, tainted)  # a pattern naming ``sys.path``
    elif isinstance(part, ast.Delete):
        targets = part.targets
    elif isinstance(part, (ast.For, ast.AsyncFor, ast.comprehension)):
        targets = [part.target]
    elif isinstance(part, (ast.With, ast.AsyncWith)):
        targets = [i.optional_vars for i in part.items if i.optional_vars is not None]
    else:
        return False
    return any(_writes_foreign_path(t, tainted) for t in targets)


def _writes_foreign_path(target: ast.expr, tainted: set[str]) -> bool:
    """A binding target that stores into ``<expr>.path`` or its elements, however nested
    (tuple, list, starred). Storing to the attribute itself counts for any receiver; element or
    slice stores and ``del`` count when the receiver is ``sys`` or built from it."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_writes_foreign_path(t, tainted) for t in target.elts)
    if isinstance(target, ast.Starred):
        return _writes_foreign_path(target.value, tainted)
    if isinstance(target, ast.Subscript):
        return _foreign_path(target.value, tainted)  # element or slice assignment, ``del``
    return _foreign_path(target, tainted, any_receiver=True)


def _is_path_edit_statement(node: ast.AST, tainted: set[str], text: str) -> bool:
    for part in ast.walk(node):
        if _edits_foreign_path(part, tainted):
            return True
        if (
            isinstance(part, ast.Attribute)
            and part.attr == "path"
            and isinstance(part.value, ast.Name)
            and part.value.id in tainted
        ):
            return True
    return any(word in text for word in PATH_WORDS)

"""Which statements edit the module search path (#1115, #1948): ``sys.path`` under any alias.

Default untrusted: every ``<x>.path`` counts, except one on a receiver that
``candidate_alias_trust.trusted_receivers`` proves is an ordinary parameter."""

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


def _foreign_path(node: ast.AST | None, trusted: frozenset[str], *, store: bool = False) -> bool:
    """``<expr>.path`` whatever the receiver, unless it is a trusted parameter (``entry.path``).
    A plain ``<x>.path = ...`` store (``store``) counts for every receiver."""
    if not (isinstance(node, ast.Attribute) and node.attr == "path"):
        return False
    return store or not (isinstance(node.value, ast.Name) and node.value.id in trusted)


def _own_receiver(path: ast.AST, trusted: frozenset[str]) -> bool:
    """``self.path`` / ``cls.path`` where ``self`` / ``cls`` is a trusted parameter."""
    owner = getattr(path, "value", None)
    return isinstance(owner, ast.Name) and owner.id in {"self", "cls"} and owner.id in trusted


def _edits_foreign_path(part: ast.AST, trusted: frozenset[str]) -> bool:
    """``<x>.path`` edited, aliased or handed to a call: mutator calls, element or slice
    assignment, ``del``, a stored alias. A plain ``<x>.path`` store counts whatever ``<x>`` is;
    reads and element stores on a trusted parameter (``entry.path``) do not."""
    if isinstance(part, ast.Attribute):
        # any mutator taken from a ``<x>.path`` receiver, called or not (stored, passed, decorator);
        # only a trusted method's own ``self`` / ``cls`` is let through
        return (
            part.attr in _PATH_HOT
            and _foreign_path(part.value, frozenset())
            and not _own_receiver(part.value, trusted)
        )
    if isinstance(part, ast.Call):
        return any(
            _foreign_path(arg, trusted) for arg in (*part.args, *(k.value for k in part.keywords))
        )
    targets: list[ast.expr]
    if isinstance(part, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
        targets = part.targets if isinstance(part, ast.Assign) else [part.target]
        if _foreign_path(getattr(part, "value", None), trusted):
            return True  # a stored alias of the search path
    elif isinstance(part, ast.NamedExpr):
        return _foreign_path(part.value, trusted)  # walrus alias of the search path
    elif isinstance(part, ast.arguments):  # a default value binds the search path to a parameter
        return any(_foreign_path(d, trusted) for d in (*part.defaults, *part.kw_defaults))
    elif isinstance(part, ast.MatchValue):
        return _foreign_path(part.value, trusted)  # a pattern naming ``<x>.path``
    elif isinstance(part, ast.Delete):
        targets = part.targets
    elif isinstance(part, (ast.For, ast.AsyncFor, ast.comprehension)):
        targets = [part.target]
    elif isinstance(part, (ast.With, ast.AsyncWith)):
        targets = [i.optional_vars for i in part.items if i.optional_vars is not None]
    else:
        return False
    return any(_writes_foreign_path(t, trusted) for t in targets)


def _writes_foreign_path(target: ast.expr, trusted: frozenset[str]) -> bool:
    """A binding target that stores into ``<expr>.path`` or its elements, however nested
    (tuple, list, starred). Storing to the attribute itself counts for any receiver; element or
    slice stores and ``del`` count unless the receiver is a trusted parameter."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_writes_foreign_path(t, trusted) for t in target.elts)
    if isinstance(target, ast.Starred):
        return _writes_foreign_path(target.value, trusted)
    if isinstance(target, ast.Subscript):
        return _foreign_path(target.value, trusted)  # element or slice assignment, ``del``
    return _foreign_path(target, trusted, store=True)


def _is_path_edit_statement(
    node: ast.AST, trusted: frozenset[str], sys_names: set[str], text: str
) -> bool:
    for part in ast.walk(node):
        if _edits_foreign_path(part, trusted):
            return True
        if (
            isinstance(part, ast.Attribute)
            and part.attr == "path"
            and isinstance(part.value, ast.Name)
            and (part.value.id == "sys" or part.value.id in sys_names)
        ):
            return True
    return any(word in text for word in PATH_WORDS)

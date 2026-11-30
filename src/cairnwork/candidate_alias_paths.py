"""Which statements edit the module search path (#1115, #1948): ``sys.path`` under any alias.

Default untrusted: every ``<x>.path`` counts (main's rule). Exactly two shapes are let through,
and only on a receiver that ``candidate_alias_trust.trusted_receivers`` proves is an ordinary
parameter (the frozen honest cases RT1 to RT3): ``<param>.path`` as a positional argument of a
call (``os.stat(entry.path)``), and ``self.path.append(...)`` on a trusted ``self``."""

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


_NONE: frozenset[str] = frozenset()


def _foreign_path(node: ast.AST | None, trusted: frozenset[str] = _NONE) -> bool:
    """``<expr>.path`` whatever the receiver, unless it is a trusted parameter (``entry.path``)."""
    if not (isinstance(node, ast.Attribute) and node.attr == "path"):
        return False
    return not (isinstance(node.value, ast.Name) and node.value.id in trusted)


def _own_append(part: ast.Attribute, trusted: frozenset[str]) -> bool:
    """``self.path.append`` where ``self`` is a trusted parameter."""
    owner = getattr(part.value, "value", None)
    return (
        part.attr == "append"
        and isinstance(owner, ast.Name)
        and owner.id == "self"
        and "self" in trusted
    )


def _edits_foreign_path(part: ast.AST, trusted: frozenset[str]) -> bool:
    """``<x>.path`` edited, aliased or handed to a call: mutator calls, element or slice
    assignment, ``del``, a stored alias, a plain ``<x>.path`` store. Only the two shapes in the
    module docstring on a trusted parameter do not count."""
    if isinstance(part, ast.Attribute):
        # any mutator taken from a ``<x>.path`` receiver, called or not (stored, passed, decorator);
        # only ``self.path.append`` on a trusted ``self`` is let through
        return (
            part.attr in _PATH_HOT and _foreign_path(part.value) and not _own_append(part, trusted)
        )
    if isinstance(part, ast.Call):
        return any(_foreign_path(a, trusted) for a in part.args) or any(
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
    return any(_writes_foreign_path(t) for t in targets)


def _writes_foreign_path(target: ast.expr) -> bool:
    """A binding target that stores into ``<expr>.path`` or its elements, however nested
    (tuple, list, starred), for any receiver: the attribute itself, an element, a slice, ``del``."""
    if isinstance(target, (ast.Tuple, ast.List)):
        return any(_writes_foreign_path(t) for t in target.elts)
    if isinstance(target, ast.Starred):
        return _writes_foreign_path(target.value)
    if isinstance(target, ast.Subscript):
        return _foreign_path(target.value)  # element or slice assignment, ``del``
    return _foreign_path(target)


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

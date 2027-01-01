"""Facts about one test name for the P2P classifier child: whether the test commit edited the
parametrize cases of a test pytest still collects (#2223), and whether collect-only saw it."""

from __future__ import annotations

import ast
import copy
from functools import cache

from cairnwork.node_file import file_part
from cairnwork.p2p_bindings import binds_in_scope, rebinds_by_string
from cairnwork.p2p_nodes import skeleton

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)
# builtins an annotation may subscript or combine, while the file binds no other thing to the name
_TYPES = ("bool", "bytes", "dict", "float", "frozenset", "int", "list", "set", "str", "tuple")


@cache  # once per function, however many of its cases are gone
def cases_edited(base, test, chain: tuple[str, ...], defines) -> bool:
    """Both files define the test at ``chain`` itself, its ``pytest.mark.parametrize`` decorators
    or those of its classes differ, and nothing else differs but other test functions
    (``_rest``). A case that goes away any other way (a fixture's params, a hook, a constant the
    decorator only names), any other code that changed (an added import or helper too), a name
    bound a second time, a ``pytest`` that is not plainly the imported one, or an added,
    removed or moved import-time expression that may run code (a changed ``parametrize`` takes
    literals only) is not shown to be an edit of the cases: it stays
    dropped. The caller also requires that the test commit changes no other file."""
    *owners, name = chain
    if not (defines(base, owners, name) and defines(test, owners, name)):
        return False
    try:
        before, after = (_decorators(tree, chain) for tree in (base, test))
        if before is None or after is None:
            return False
        if before[0] == after[0] or before[1] != after[1]:
            return False
        if not (_plain_pytest(base) and _plain_pytest(test)):
            return False
        return _changes_are_plain(base, test, chain) and _rest(base, chain) == _rest(test, chain)
    except RecursionError:  # ast.dump of a very deep expression: not provably edited
        return False


def _decorators(tree: ast.Module, chain: tuple[str, ...]) -> tuple[list, list] | None:
    """The ``parametrize`` decorators and the other ones of each definition along ``chain``, or
    None unless every name is bound exactly once in its scope, by the class or function itself."""
    if any(isinstance(n, ast.Global) and chain[0] in n.names for n in ast.walk(tree)):
        return None
    body, marks, others = tree.body, [], []
    for part in chain:
        bound = [stmt for stmt in body if binds_in_scope(stmt, part)]
        kinds = (ast.ClassDef, *_DEFS)
        if len(bound) != 1 or not (isinstance(bound[0], kinds) and bound[0].name == part):
            return None
        split: tuple[list[str], list[str]] = ([], [])
        for d in bound[0].decorator_list:
            split[0 if _is_parametrize(d) else 1].append(ast.dump(d))
        marks.append(split[0])
        others.append(split[1])
        body = bound[0].body
    return marks, others


def _is_parametrize(node: ast.expr) -> bool:
    return isinstance(node, ast.Call) and ast.unparse(node.func) == "pytest.mark.parametrize"


def _plain_pytest(tree: ast.Module) -> bool:
    """Whether ``pytest`` is bound only by a plain ``import pytest`` and nothing in the file
    stores over it or its ``mark.parametrize``."""
    if any(rebinds_by_string(tree, name) for name in ("pytest", "mark", "parametrize")):
        return False
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and not isinstance(node.ctx, ast.Load):
            if _root(node) == "pytest":
                return False
        elif isinstance(node, ast.Import):
            if any(a.asname == "pytest" and a.name != "pytest" for a in node.names):
                return False
        elif isinstance(node, ast.ImportFrom):
            if any(a.name == "*" or (a.asname or a.name) == "pytest" for a in node.names):
                return False
        elif "pytest" in _bound_names(node):
            return False
    return True


def _bound_names(node: ast.AST) -> tuple:
    """The names a node other than an import binds, by its own fields."""
    if isinstance(node, ast.Name):
        return () if isinstance(node.ctx, ast.Load) else (node.id,)
    if isinstance(node, ast.Global | ast.Nonlocal):
        return tuple(node.names)
    if isinstance(node, ast.arg):
        return (node.arg,)
    if isinstance(node, ast.MatchMapping):
        return (node.rest,)
    if isinstance(node, ast.alias):  # judged with its import statement
        return ()
    return (getattr(node, "name", None),)


def _root(node: ast.expr) -> str | None:
    while isinstance(node, ast.Attribute):
        node = node.value
    return node.id if isinstance(node, ast.Name) else None


def _changes_are_plain(base: ast.Module, test: ast.Module, chain: tuple[str, ...]) -> bool:
    """Whether both files run the same code at import and collection, in the same order around
    the test at ``chain``: such code can take a case away from what another part of the file
    builds, so adding, removing or moving it is not an edit of the cases."""
    types = {t for t in _TYPES if not (_rebound(base, t) or _rebound(test, t))}
    return _run_order(base, chain, types) == _run_order(test, chain, types)


def _rebound(tree: ast.Module, name: str) -> bool:
    """Whether anything in the file, an import too, may bind the builtin ``name`` (``*`` imports
    are already refused by ``_plain_pytest``)."""
    return rebinds_by_string(tree, name) or any(
        (n.asname or n.name.partition(".")[0]) == name
        if isinstance(n, ast.alias)
        else name in _bound_names(n)
        for n in ast.walk(tree)
    )


def _run_order(tree: ast.Module, chain: tuple[str, ...], types: set[str]) -> list[str]:
    """In source order: an empty string where the test at ``chain`` is defined, and the dump of
    each import-time expression of a test function (or of a class on ``chain``) that may run
    code of the file."""
    found = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.ClassDef, *_DEFS))
        and (node.name in chain or (isinstance(node, _DEFS) and node.name.startswith("test")))
    ]
    order = []
    for node in sorted(found, key=lambda node: node.lineno):
        if node.name == chain[-1]:
            order.append("")
        order += [ast.dump(e) for e, note in _import_time(node) if not _plain(e, note, types)]
    return order


def _import_time(node) -> list[tuple[ast.expr, bool]]:
    """The expressions a definition runs when it is made, each with whether it annotates."""
    found = [(d, False) for d in node.decorator_list]
    if isinstance(node, _DEFS):
        args = node.args
        found += [(d, False) for d in [*args.defaults, *args.kw_defaults] if d is not None]
        every = [*args.posonlyargs, *args.args, *args.kwonlyargs, args.vararg, args.kwarg]
        notes = [node.returns, *(a.annotation for a in every if a is not None)]
        found += [(n, True) for n in notes if n is not None]
    return found


def _plain(expr: ast.expr, annotation: bool, types: set[str]) -> bool:
    """Names, constants, lists and tuples of them, ``pytest`` attributes, and ``pytest`` marks or
    params of literals: nothing that runs other code. An annotation may also subscript and ``|``
    the builtin ``types``."""
    plain = (
        ast.Constant,
        ast.Name,
        ast.List,
        ast.Tuple,
        ast.keyword,
        ast.expr_context,
        ast.unaryop,
        *((ast.BitOr,) if annotation else ()),
    )
    for node in ast.walk(expr):
        if isinstance(node, plain):
            continue
        if isinstance(node, ast.UnaryOp) and isinstance(node.operand, ast.Constant):
            continue
        if isinstance(node, ast.Attribute) and _root(node) == "pytest":
            continue
        if isinstance(node, ast.Call) and _plain_call(node):
            continue
        if annotation and isinstance(node, ast.Subscript | ast.BinOp):
            if all(n.id in types for n in ast.walk(node) if isinstance(n, ast.Name)):
                continue
        return False
    return True


def _plain_call(call: ast.Call) -> bool:
    """A ``pytest`` mark or param given only literals and named keywords. pytest iterates or calls
    what ``parametrize`` is given, and a mark applies itself to an object it is handed, so a name
    or a ``**`` mapping there can run code of the file."""
    func = ast.unparse(call.func)
    if _root(call.func) != "pytest":  # a call of a call too: ``pytest.mark.x()(test_a)``
        return False
    if not (func == "pytest.param" or func.startswith("pytest.mark.")):
        return False
    return all(_literal(a) for a in call.args) and all(
        k.arg is not None and _literal(k.value) for k in call.keywords
    )


def _literal(node: ast.expr) -> bool:
    """Whether a value names nothing of the file: no name in it, and no attribute but a
    ``pytest`` mark. ``_plain`` walks into calls and unary operators and judges them itself."""
    if isinstance(node, ast.Constant | ast.Call | ast.UnaryOp):
        return True
    if isinstance(node, ast.List | ast.Tuple):
        return all(_literal(item) for item in node.elts)
    return isinstance(node, ast.Attribute) and ast.unparse(node).startswith("pytest.mark.")


def _rest(tree: ast.Module, chain: tuple[str, ...]) -> tuple[list[str], list[str]]:
    """What must not differ: the file without the test at ``chain`` and without the cases of its
    classes, compared as ``p2p_nodes.skeleton`` does (other test functions left out). A function
    that only has a test's name (a fixture, a helper the file calls) is compared too."""
    rest = ast.Module(body=_without(tree.body, chain), type_ignores=[])
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}  # the test's decorators too
    not_tests = [
        ast.dump(n)
        for n in ast.walk(rest)
        if isinstance(n, _DEFS)
        and n.name.startswith("test")
        and (
            n.name in used
            or any(not ast.unparse(d).startswith("pytest.mark.") for d in n.decorator_list)
        )
    ]
    return skeleton(rest), not_tests


def _without(body: list[ast.stmt], chain: tuple[str, ...]) -> list[ast.stmt]:
    """``body`` without the function at ``chain``, its classes stripped of ``parametrize``."""
    head, *tail = chain
    out = []
    for node in body:
        if isinstance(node, (ast.ClassDef, *_DEFS)) and node.name == head:
            if not tail:
                continue
            node = copy.copy(node)
            node.decorator_list = [d for d in node.decorator_list if not _is_parametrize(d)]
            node.body = _without(node.body, tuple(tail))
        out.append(node)
    return out


def runtime_exposes(exposed, path: str, name: str) -> bool:
    """Whether collect-only found an uncollected live test with this name in the file."""
    return exposed is None or any(
        file_part(item) == path and item.rpartition("::")[2] == name for item in exposed
    )

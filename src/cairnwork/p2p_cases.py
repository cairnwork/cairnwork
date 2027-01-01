"""Facts about one test name for the P2P classifier child: whether the test commit edited the
parametrize cases of a test pytest still collects (#2223), and whether collect-only saw it."""

from __future__ import annotations

import ast
import copy
from functools import cache

from cairnwork.node_file import file_part
from cairnwork.p2p_bindings import binds_in_scope
from cairnwork.p2p_nodes import skeleton

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef)


@cache  # once per function, however many of its cases are gone
def cases_edited(base, test, chain: tuple[str, ...], defines) -> bool:
    """Both files define the test at ``chain`` itself, its ``pytest.mark.parametrize`` decorators
    or those of its classes differ, and nothing else differs but other test functions
    (``_rest``). A case that goes away any other way (a fixture's params, a hook, a constant the
    decorator only names), any other code that changed (an added import or helper too), or a
    name bound a second time is not shown to be an edit of the cases: it stays dropped."""
    *owners, name = chain
    if not (defines(base, owners, name) and defines(test, owners, name)):
        return False
    try:
        before, after = (_decorators(tree, chain) for tree in (base, test))
        if before is None or after is None:
            return False
        if before[0] == after[0] or before[1] != after[1]:
            return False
        return _rest(base, chain) == _rest(test, chain)
    except RecursionError:  # ast.dump of a very deep expression: not provably edited
        return False


def only_test_modules(changed: list[str] | None, path: str) -> bool:
    """Whether every file the test commit changed is ``path`` or named as a test module: a
    helper or data file can hold the cases the decorator only names."""
    return changed is not None and all(
        item == path or _test_module(item.rpartition("/")[2]) for item in changed
    )


def _test_module(file: str) -> bool:
    return file.endswith(".py") and (file.startswith("test_") or file.endswith("_test.py"))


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

"""Facts about one test name for the P2P classifier child: whether the test commit edited the
parametrize cases of a test pytest still collects (#2223), and whether collect-only saw it."""

from __future__ import annotations

import ast

from cairnwork.node_file import file_part
from cairnwork.p2p_bindings import binds_in_scope


def cases_edited(base, test, owners: list[str], name: str, defines) -> bool:
    """Both files define the test itself and only the ``pytest.mark.parametrize`` decorators on it
    or its classes differ. A case that goes away any other way (a fixture's params, a hook, a
    constant the decorator only names), another decorator that changed, or a name bound a second
    time is not shown to be an edit of the cases: it stays dropped."""
    if not (defines(base, owners, name) and defines(test, owners, name)):
        return False
    try:
        before, after = (_decorators(tree, [*owners, name]) for tree in (base, test))
    except RecursionError:  # ast.dump of a very deep expression: not provably edited
        return False
    if before is None or after is None:
        return False
    return before[0] != after[0] and before[1] == after[1]


def _decorators(tree: ast.Module, chain: list[str]) -> tuple[list, list] | None:
    """The ``parametrize`` decorators and the other ones of each definition along ``chain``, or
    None unless every name is bound exactly once in its scope, by the class or function itself."""
    if any(isinstance(n, ast.Global) and chain[0] in n.names for n in ast.walk(tree)):
        return None
    body, marks, others = tree.body, [], []
    for part in chain:
        bound = [stmt for stmt in body if binds_in_scope(stmt, part)]
        kinds = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        if len(bound) != 1 or not (isinstance(bound[0], kinds) and bound[0].name == part):
            return None
        split: tuple[list[str], list[str]] = ([], [])
        for d in bound[0].decorator_list:
            case = isinstance(d, ast.Call) and ast.unparse(d.func) == "pytest.mark.parametrize"
            split[0 if case else 1].append(ast.dump(d))
        marks.append(split[0])
        others.append(split[1])
        body = bound[0].body
    return marks, others


def runtime_exposes(exposed, path: str, name: str) -> bool:
    """Whether collect-only found an uncollected live test with this name in the file."""
    return exposed is None or any(
        file_part(item) == path and item.rpartition("::")[2] == name for item in exposed
    )

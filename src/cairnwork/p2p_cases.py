"""Facts about one test name for the P2P classifier child: whether the test commit edited the
parametrize cases of a test pytest still collects (#2223), and whether collect-only saw it."""

from __future__ import annotations

import ast

from cairnwork.node_file import file_part


def cases_edited(base, test, owners: list[str], name: str, defines) -> bool:
    """Both files define the test itself and the ``parametrize`` decorators on it or its classes
    differ. A case that goes away any other way (a fixture's params, a hook, a constant the
    decorator only names) is not shown to be an edit of the cases: it stays dropped."""
    if not (defines(base, owners, name) and defines(test, owners, name)):
        return False
    try:
        return _marks(base, [*owners, name]) != _marks(test, [*owners, name])
    except RecursionError:  # ast.dump of a very deep expression: not provably edited
        return False


def _marks(tree: ast.Module, chain: list[str]) -> list[list[str]]:
    """The ``parametrize`` decorators of each definition along ``chain`` (last one of a name)."""
    body, marks = tree.body, []
    kinds = (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
    for part in chain:
        found = [n for n in body if isinstance(n, kinds) and n.name == part]
        if not found:  # defined under an ``if``: nothing to compare
            return []
        calls = [d for d in found[-1].decorator_list if isinstance(d, ast.Call)]
        marks.append(
            [ast.dump(c) for c in calls if ast.unparse(c.func).endswith("mark.parametrize")]
        )
        body = found[-1].body
    return marks


def runtime_exposes(exposed, path: str, name: str) -> bool:
    """Whether collect-only found an uncollected live test with this name in the file."""
    return exposed is None or any(
        file_part(item) == path and item.rpartition("::")[2] == name for item in exposed
    )
